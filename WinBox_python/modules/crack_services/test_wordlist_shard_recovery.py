"""分区恢复的常数级快路径、事务回退、进度监督及取消边界。"""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import wordlist_parallel_worker as worker
from . import wordlist_parallel_store as pool
from . import wordlist_entry_store as entries
from . import wordlist_operations as engine
from . import test_wordlist_compare_recovery as fixtures


class ShardRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def seed(self, future=False, membership=True):
        with closing(worker._open_shard(self.root, 0, 0, [], 8192, True, membership)) as db:
            statement = ("INSERT INTO entries(value,born) VALUES (?,3)" if membership else
                         "INSERT INTO entries(value,tag,born) VALUES (?,0,3)")
            db.executemany(statement, ((f"key-{i:08d}".encode(),) for i in range(30000)))
            if membership:
                db.execute("DELETE FROM entry_delta")
            if future:
                statement = ("INSERT INTO entries(value,born) VALUES (?,4)" if membership else
                             "INSERT INTO entries(value,tag,born) VALUES (?,0,4)")
                db.execute(statement, (b"unconfirmed",))
            db.execute("UPDATE meta SET epoch=?", (4 if future else 3,))
            db.commit()

    def test_matching_epoch_never_scans_or_rewrites_entries(self):
        self.seed()
        connect = sqlite3.connect
        statements = []
        def traced(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db
        with patch.object(worker.sqlite3, "connect", traced), closing(
                worker._open_shard(self.root, 0, 3, [], 8192, False, True)) as db:
            self.assertEqual(db.total_changes, 0)
        self.assertFalse(any("entries" in sql.lower() for sql in statements), statements)

    def test_future_epoch_only_removes_unconfirmed_rows_and_emits_real_work(self):
        self.seed(future=True)
        activity = []
        clock = iter(range(1000))
        with patch.object(worker.time, "monotonic", side_effect=lambda: next(clock)), closing(
                worker._open_shard(self.root, 0, 3, [], 8192, False, True, activity.append)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 30000)
            self.assertIsNone(db.execute("SELECT 1 FROM entries WHERE value=?", (b"unconfirmed",)).fetchone())
            self.assertEqual(db.execute("SELECT epoch FROM meta").fetchone()[0], 3)
        self.assertEqual(activity[0]["phase"], "opening")
        self.assertEqual(activity[-1]["phase"], "ready")
        self.assertTrue(any(row["phase"] == "rollback" for row in activity))

    def test_cancelled_rollback_keeps_old_transaction_and_can_retry(self):
        self.seed(future=True)
        stopped = Event()
        def activity(value):
            if value["phase"] == "rollback":
                stopped.set()
        with self.assertRaisesRegex(sqlite3.OperationalError, "interrupted"):
            worker._open_shard(self.root, 0, 3, [], 8192, False, True, activity, stopped.is_set)
        with closing(sqlite3.connect(worker.shard_path(self.root, 0))) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 30001)
            self.assertEqual(db.execute("SELECT epoch FROM meta").fetchone()[0], 4)
        with closing(worker._open_shard(self.root, 0, 3, [], 8192, False, True)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 30000)

    def test_equal_epoch_still_applies_legacy_invalid_sources(self):
        self.seed(membership=False)
        with closing(worker._open_shard(self.root, 0, 3, [0], 8192, False)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 0)


class RecoveryWaitTests(unittest.TestCase):
    def receive(self, events, count=1, deadline=None, recovering=True):
        store = pool.ParallelEntries.__new__(pool.ParallelEntries)
        store.shards = count
        store._recovery_deadline = deadline
        store._recovery_progress = lambda value: None
        store._work_progress = lambda value: None
        clock = [0.0]
        messages = [[] for _ in range(count)]
        pipes = [SimpleNamespace() for _ in range(count)]
        for index, pipe in enumerate(pipes):
            pipe.recv = lambda i=index: messages[i].pop(0)
        store.children = [(SimpleNamespace(sentinel=object(), exitcode=1), pipe) for pipe in pipes]
        pending = list(events)
        def wait(handles, timeout):
            if not pending or pending[0][0] > clock[0] + timeout:
                clock[0] += timeout
                return []
            when, index, reply = pending.pop(0)
            clock[0] = when
            messages[index].append(reply)
            return [pipes[index]]
        with patch.object(pool.time, "monotonic", side_effect=lambda: clock[0]), patch.object(pool, "wait", wait):
            return store._receive(range(count), recovering=recovering)

    @staticmethod
    def progress(steps):
        return None, dict(shard=0, phase="rollback", steps=steps)

    def test_real_progress_can_exceed_old_absolute_two_minute_limit(self):
        self.assertEqual(self.receive([(80, 0, self.progress(10000)),
            (160, 0, self.progress(20000)), (240, 0, (True, 123))]), [123])

    def test_progress_from_one_worker_does_not_hide_another_stalled_worker(self):
        with self.assertRaisesRegex(RuntimeError, "恢复无响应"):
            self.receive([(80, 0, self.progress(10000)), (160, 0, self.progress(20000))], count=2)

    def test_repeated_status_without_work_does_not_extend_deadline(self):
        with self.assertRaisesRegex(RuntimeError, "恢复无响应"):
            self.receive([(80, 0, self.progress(10000)), (160, 0, self.progress(10000)),
                          (240, 0, (True, 123))])

    def test_overall_deadline_still_bounds_busy_recovery(self):
        with self.assertRaisesRegex(RuntimeError, "任务期限"):
            self.receive([(80, 0, self.progress(10000)), (160, 0, self.progress(20000))], deadline=150)

    def test_normal_command_with_real_progress_can_finish_after_two_minutes(self):
        self.assertEqual(self.receive([(80, 0, self.progress(10000)),
            (160, 0, self.progress(20000)), (240, 0, (True, 123))], recovering=False), [123])

    def test_normal_command_repeated_message_does_not_hide_stall(self):
        with self.assertRaises(RuntimeError):
            self.receive([(80, 0, self.progress(10000)), (160, 0, self.progress(10000)),
                          (240, 0, (True, 123))], recovering=False)

    def test_normal_command_one_busy_worker_cannot_extend_another(self):
        with self.assertRaises(RuntimeError):
            self.receive([(80, 0, self.progress(10000)), (160, 0, self.progress(20000))],
                         count=2, recovering=False)


class CompareInitializationCancelTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.CompareRecoveryTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_cancel_new_initialization_does_not_commit_incomplete_shard_layout(self):
        case = self.case
        stopped = Event()
        original = engine._Control.report
        def report(control, phase, *args, **kwargs):
            if phase == "准备去重索引":
                stopped.set()
                control.check()
            return original(control, phase, *args, **kwargs)
        with patch.object(entries, "resource_plan", return_value=(2, 32768)), \
                patch.object(engine._Control, "report", report), self.assertRaises(engine.WordlistCancelled):
            engine.run_wordlist_operation(case.request, stopped, None)
        self.assertNotIn("entry_storage", case.state())
        with patch.object(entries, "resource_plan", return_value=(2, 32768)):
            result = engine.run_wordlist_operation(case.request, None, None)
        self.assertEqual(Path(result["files"][0]).read_bytes(), case.target.read_bytes())

    def test_cancel_existing_recovery_keeps_root_checkpoint_and_retry_output(self):
        case = self.case
        with patch.object(entries, "resource_plan", return_value=(2, 32768)):
            case.pause()
        saved = case.state()
        stopped = Event()
        original = engine._Control.report
        def report(control, phase, *args, **kwargs):
            if phase == "恢复去重进度":
                stopped.set()
                control.check()
            return original(control, phase, *args, **kwargs)
        with patch.object(entries, "resource_plan", return_value=(3, 32768)), \
                patch.object(engine._Control, "report", report), self.assertRaises(engine.WordlistCancelled):
            engine.run_wordlist_operation(case.request, stopped, None)
        self.assertEqual(case.state(), saved)
        with patch.object(entries, "resource_plan", return_value=(3, 32768)):
            result = engine.run_wordlist_operation(case.request, None, None)
        self.assertEqual(Path(result["files"][0]).read_bytes(), case.target.read_bytes())


if __name__ == "__main__":
    unittest.main()
