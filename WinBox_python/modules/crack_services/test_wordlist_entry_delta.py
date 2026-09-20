"""短期撤回清单：精确回退、旧进度兼容以及不扫描已确认的历史库。"""

from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

from . import test_wordlist_shard_recovery as fixtures
from . import wordlist_parallel_worker as worker


class EntryDeltaTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.ShardRecoveryTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_rollback_uses_primary_key_not_history_scan(self):
        self.case.seed(future=True)
        path = worker.shard_path(self.case.root, 0)
        with closing(sqlite3.connect(path)) as db:
            plan = db.execute("EXPLAIN QUERY PLAN DELETE FROM entries WHERE value IN "
                              "(SELECT value FROM entry_delta WHERE born>?)", (3,)).fetchall()
            self.assertTrue(any("SEARCH entries USING PRIMARY KEY" in row[3] for row in plan), plan)
            self.assertFalse(any("SCAN entries" in row[3] for row in plan), plan)
        with closing(worker._open_shard(self.case.root, 0, 3, [], 8192, False, True)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 30000)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entry_delta").fetchone()[0], 0)

    def test_legacy_future_checkpoint_migrates_once(self):
        self.case.seed(future=True)
        with closing(sqlite3.connect(worker.shard_path(self.case.root, 0))) as db:
            db.execute("DROP TRIGGER entry_delta_insert")
            db.execute("DROP TABLE entry_delta")
            db.commit()
        with closing(worker._open_shard(self.case.root, 0, 3, [], 8192, False, True)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 30000)
            db.execute("INSERT INTO entries VALUES (?,4)", (b"new-key",))
            self.assertEqual(db.execute("SELECT value FROM entry_delta").fetchall(), [(b"new-key",)])

    def test_failed_recovery_commit_preserves_delta_for_retry(self):
        self.case.seed(future=True)
        connect = sqlite3.connect
        class FailedCommit(sqlite3.Connection):
            def commit(self):
                raise OSError("synthetic commit failure")
        def connect_failing(*args, **kwargs):
            return connect(*args, **dict(kwargs, factory=FailedCommit))
        with patch.object(worker.sqlite3, "connect", connect_failing), self.assertRaises(OSError):
            worker._open_shard(self.case.root, 0, 3, [], 8192, False, True)
        with closing(connect(worker.shard_path(self.case.root, 0))) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 30001)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entry_delta").fetchone()[0], 1)
        with closing(worker._open_shard(self.case.root, 0, 3, [], 8192, False, True)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 30000)

    def test_incomplete_delta_is_rejected(self):
        self.case.seed()
        with closing(sqlite3.connect(worker.shard_path(self.case.root, 0))) as db:
            db.execute("DROP TRIGGER entry_delta_insert")
            db.commit()
        with self.assertRaises(ValueError):
            worker._open_shard(self.case.root, 0, 3, [], 8192, False, True)

    def test_legacy_migration_failure_is_atomic_and_can_retry(self):
        self.case.seed()
        path = worker.shard_path(self.case.root, 0)
        with closing(sqlite3.connect(path)) as db:
            db.execute("DROP TRIGGER entry_delta_insert")
            db.execute("DROP TABLE entry_delta")
            db.commit()
        connect = sqlite3.connect
        class FailedMigration(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                if sql.startswith("CREATE TRIGGER entry_delta_insert"):
                    raise OSError("synthetic migration interruption")
                return super().execute(sql, *args, **kwargs)
        def connect_failing(*args, **kwargs):
            return connect(*args, **dict(kwargs, factory=FailedMigration))
        with patch.object(worker.sqlite3, "connect", connect_failing), self.assertRaises(OSError):
            worker._open_shard(self.case.root, 0, 3, [], 8192, False, True)
        with closing(connect(path)) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='entry_delta'").fetchone())
        with closing(worker._open_shard(self.case.root, 0, 3, [], 8192, False, True)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 30000)
