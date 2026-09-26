"""Synthetic resource failures and mixed-progress restart coverage."""

import io
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch
from PySide6.QtCore import QObject, Signal, Qt

from .test_crack_queue import FakeProcess
from . import test_gpu_batch as fixtures
from .test_gpu_batch import GpuBatchFixture, record, result
from .hashcat_runner import HashcatRunner
from .gpu_batch_workspaces import BatchWorkspaces


class ResultQueryProbe(QObject):
    ready = Signal()


class GpuBatchSafetyTests(GpuBatchFixture):
    make_session = fixtures.GpuBatchTests.make_session

    def failed_process(self, text):
        process = FakeProcess(code=255)
        process.stdout = io.BytesIO(text)
        return process

    def memory_failure_with_files(self, files):
        folders = []
        def spawn(args, **kwargs):
            if not self.args:
                folder = Path(args[args.index("--restore-file-path") + 1]).parent
                folders.append(folder)
                for name, raw in files.items():
                    (folder / name).write_bytes(raw)
                process = self.failed_process(b"CUDA_ERROR_OUT_OF_MEMORY\n")
            else:
                process = FakeProcess()
            self.factory = lambda: process
            return self.spawn(args, **kwargs)
        self.popen.side_effect = spawn
        return folders

    def check_memory_and_hit(self, count):
        self.memory_failure_with_files({"results.txt": b"".join(result(i) for i in range(1, count + 1))})
        states = []
        self.service.snapshotChanged.connect(lambda s: states.append(tuple(t.status for t in s.targets)))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        expected = ["cracked"] * count + ["exhausted"] * (2 - count)
        self.assertEqual([t.status for t in self.service.snapshot.targets], expected)
        self.assertEqual(len(self.args), 3 - count)
        for index in range(count):
            first = next(i for i, row in enumerate(states) if row[index] == "cracked")
            self.assertTrue(all(row[index] == "cracked" for row in states[first:]))
            self.assertEqual(self.service.password_for_display(self.service.snapshot.targets[index]), "password")
        if count == 1:
            merged = Path(self.args[-1][self.args[-1].index("-m") + 2]).read_text(encoding="ascii")
            self.assertNotIn(f"{1:032x}", merged)
            self.assertIn(f"{2:032x}", merged)

    def test_memory_failure_does_not_requeue_confirmed_hit(self):
        self.check_memory_and_hit(1)

    def test_memory_failure_with_all_hits_does_not_start_empty_batch(self):
        self.check_memory_and_hit(2)

    def test_result_query_failure_prevents_shrink_and_preserves_potfile(self):
        original = b"synthetic confirmed result for later recovery\n"
        folders = self.memory_failure_with_files({"hashcat.potfile": original})
        self.batch_query.return_value = subprocess.CompletedProcess([], 1, b"")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertEqual((folders[0] / "hashcat.potfile").read_bytes(), original)
        self.assertTrue(all(t.status == "failed" for t in self.service.snapshot.targets))
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))
        self.assertFalse(self.service.history.records)
        self.batch_query.assert_called_once()

    def test_result_save_failure_prevents_shrink_and_preserves_output(self):
        from .atomic_json import AtomicJsonSnapshots
        raw = result(1)
        folders = self.memory_failure_with_files({"results.txt": raw})
        save = AtomicJsonSnapshots.save
        def failing_save(store, data):
            if store.path.name == "gpu-result.json":
                raise OSError("synthetic result storage failure")
            return save(store, data)
        with patch.object(AtomicJsonSnapshots, "save", failing_save):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertEqual((folders[0] / "results.txt").read_bytes(), raw)
        self.assertTrue(all(t.status == "failed" for t in self.service.snapshot.targets))
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))
        self.assertFalse(self.service.history.records)

    def test_cleanup_failure_revokes_previously_safe_shrink(self):
        folders = self.memory_failure_with_files({"results.txt": b""})
        close = HashcatRunner.close
        def failing_close(runner):
            close(runner)
            raise OSError("synthetic post-cleanup failure")
        with patch.object(HashcatRunner, "close", failing_close):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertTrue((folders[0] / "manifest.json").exists())
        self.assertTrue(all(t.status == "failed" for t in self.service.snapshot.targets))
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))

    def test_mixed_progress_restart_covers_every_candidate(self):
        coverage, launches = set(), []
        stopped = False
        dictionaries = {"dict.txt": 12, "next.txt": 7}
        for name, count in dictionaries.items():
            (self.root / name).write_bytes(b"".join(f"guess{i:04d}\n".encode() for i in range(count)))
        self.options["dictionaries"].append({"path": str(self.root / "next.txt"), "enabled": True})
        def spawn(args, **kwargs):
            nonlocal stopped
            restore = Path(args[args.index("--restore-file-path") + 1])
            if "--restore" in args:
                saved = json.loads(restore.read_text(encoding="ascii"))
                dictionary, start = Path(saved["dictionary"]), saved["next"]
            else:
                dictionary, start = Path(args[-1]), 0
            members = [int(line.split("*")[2], 16) for line in
                       (restore.parent / "targets.22000").read_text(encoding="ascii").splitlines()]
            count = len(dictionary.read_bytes().splitlines())
            stop = not stopped and dictionary.name == "next.txt"
            end = 3 if stop else count
            coverage.update((member, dictionary.name, index) for member in members for index in range(start, end))
            launches.append((dictionary.name, members, start, end))
            if stop:
                stopped = True
                restore.write_text(json.dumps({"dictionary": str(dictionary), "next": end}), encoding="ascii")
                self.service._worker._cancel.set()
                self.service._worker._runner.request_stop()
            self.factory = lambda: FakeProcess(code=2 if stop else 1)
            return self.spawn(args, **kwargs)
        self.popen.side_effect = spawn
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.add_new_target()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        expected = {(member, name, index) for member in (1, 2, 3)
                    for name, count in dictionaries.items() for index in range(count)}
        self.assertEqual(len(expected), 57)
        self.assertEqual(coverage, expected, launches)
        self.assertIn(("next.txt", [1, 2], 3, 7), launches)
        self.assertIn(("next.txt", [3], 0, 7), launches)
        self.assertTrue(all(t.status == "exhausted" for t in self.service.snapshot.targets))

    def test_memory_failure_splits_without_completion_or_generic_retries(self):
        sizes = []
        def spawn(args, **kwargs):
            sizes.append(len(Path(args[args.index("-m") + 2]).read_bytes().splitlines()))
            self.factory = (lambda: self.failed_process(b"Not enough allocatable device memory for this attack.\n")) if sizes[-1] > 1 else FakeProcess
            return self.spawn(args, **kwargs)
        self.popen.side_effect = spawn
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(sizes, [2, 1, 1], self.messages)
        self.assertTrue(all(t.status == "exhausted" for t in self.service.snapshot.targets))
        self.assertTrue(any("每批最多 1" in text for text, _ in self.messages))

    def test_device_failure_stops_once_and_never_exhausts(self):
        self.factory = lambda: self.failed_process(b"CUDA_ERROR_ILLEGAL_ADDRESS\n")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1, self.messages)
        self.assertTrue(all(t.status == "failed" for t in self.service.snapshot.targets))
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))

    def test_memory_failure_after_computation_does_not_split(self):
        self.factory = lambda: self.failed_process(b"Status: Running\nProgress: 10/100\nCUDA_ERROR_OUT_OF_MEMORY\n")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))

    def check_new_checkpoint_before_memory_failure(self, suffix):
        checkpoints = []
        original = b"checkpoint created after process startup"
        def spawn(args, **kwargs):
            if not self.args:
                path = Path(args[args.index("--restore-file-path") + 1] + suffix)
                checkpoints.append(path)
                path.write_bytes(original)
                process = self.failed_process(b"CUDA_ERROR_OUT_OF_MEMORY\n")
            else:
                process = FakeProcess()
            self.factory = lambda: process
            return self.spawn(args, **kwargs)
        self.popen.side_effect = spawn
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertEqual(checkpoints[0].read_bytes(), original)
        self.assertTrue(all(t.status == "failed" for t in self.service.snapshot.targets))
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))
        self.assertFalse(self.service.history.records)

    def test_new_checkpoint_before_memory_failure_prevents_shrink(self):
        self.check_new_checkpoint_before_memory_failure("")

    def test_new_pending_checkpoint_before_memory_failure_prevents_shrink(self):
        self.check_new_checkpoint_before_memory_failure(".new")

    def test_discard_unstarted_refuses_any_checkpoint_even_with_finished_marker(self):
        session, _ = self.make_session()
        session.mark_complete()
        manifest = (session.folder / "manifest.json").read_bytes()
        for suffix in (".restore", ".restore.new"):
            for original in (b"", b"checkpoint content"):
                with self.subTest(suffix=suffix, content=bool(original)):
                    checkpoint = session.folder / ("batch-" + "a" * 16 + suffix)
                    checkpoint.write_bytes(original)
                    with self.assertRaises(ValueError):
                        session.discard_unstarted()
                    self.assertEqual(checkpoint.read_bytes(), original)
                    self.assertEqual((session.folder / "manifest.json").read_bytes(), manifest)
                    self.assertIsNotNone(session.data)
                    checkpoint.unlink()

    def cancel_with_checkpoint(self, *, hit=False):
        def stop(runner, title, job_text=""):
            args = self.args[-1]
            path = Path(args[args.index("--restore-file-path") + 1])
            path.write_bytes(b"synthetic engine checkpoint")
            if hit:
                (runner.plan.session_dir / "results.txt").write_bytes(result(1))
            self.service._worker._cancel.set()
            runner.request_stop()
            return ""
        with patch.object(HashcatRunner, "_drain", stop):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        return Path(self.args[-1][self.args[-1].index("--restore-file-path") + 1])

    def add_new_target(self):
        path = self.root / "new.22000"
        path.write_text(record(3), encoding="ascii")
        new = replace(self.service.snapshot.targets[0], hash_file=str(path), target_id="new",
                      status="pending", selected=True, processed=False, result_file="", completed_preset_ids=())
        self.service.snapshot = replace(self.service.snapshot, targets=(*self.service.snapshot.targets, new))

    def mixed_restart(self, *, hit=False):
        checkpoint = self.cancel_with_checkpoint(hit=hit)
        self.assertTrue(checkpoint.exists())
        self.add_new_target()
        captured = []
        def spawn(args, **kwargs):
            folder = Path(args[args.index("--restore-file-path") + 1]).parent
            captured.append(("--restore" in args, (folder / "targets.22000").read_text(encoding="ascii")))
            return self.spawn(args, **kwargs)
        self.popen.side_effect = spawn
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(captured), 2, self.messages)
        self.assertTrue(captured[0][0], self.args)
        self.assertNotIn(f"{3:032x}", captured[0][1])
        self.assertFalse(captured[1][0], self.args)
        self.assertIn(f"{3:032x}", captured[1][1])
        self.assertNotIn(f"{2:032x}", captured[1][1])
        self.assertEqual([t.status for t in self.service.snapshot.targets],
                         ["cracked" if hit else "exhausted", "exhausted", "exhausted"], self.messages)

    def test_new_targets_do_not_inherit_old_checkpoint(self):
        self.mixed_restart()

    def test_cracked_member_removed_from_live_queue_keeps_checkpoint(self):
        self.mixed_restart(hit=True)

    def test_memory_failure_while_restoring_preserves_original_checkpoint(self):
        checkpoint = self.cancel_with_checkpoint()
        before = checkpoint.read_bytes()
        self.factory = lambda: self.failed_process(b"CUDA_ERROR_OUT_OF_MEMORY\n")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2, self.messages)
        self.assertIn("--restore", self.args[-1])
        self.assertEqual(checkpoint.read_bytes(), before)
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))

    def test_changed_workload_memory_error_does_not_delete_old_checkpoint(self):
        checkpoint = self.cancel_with_checkpoint()
        before = checkpoint.read_bytes()
        self.options["workload"] = 1
        self.factory = lambda: self.failed_process(b"CUDA_ERROR_OUT_OF_MEMORY\n")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertNotIn("--restore", self.args[-1])
        self.assertEqual(len(self.args), 2, self.messages)
        self.assertEqual(checkpoint.read_bytes(), before)

    def test_automatic_rest_keeps_same_gpu_process(self):
        from .test_checkpoint_stop import ConsoleFixture
        process = ConsoleFixture(b"Status: Running\nProgress: 10/100\n")
        write = process.write
        def command(raw):
            write(raw)
            if raw.strip() == b"r":
                process.finish()
        process.write = command
        self.factory = lambda: process
        self.options["rest_enabled"] = True
        self.assertTrue(self.service.start_async(self.options))
        self.service._worker.rest_schedule.interval = 0.03
        self.service._worker.rest_schedule.duration = 0.03
        self.finish()
        self.assertEqual(process.keys, ["p", "r"], self.messages)
        self.assertEqual(len(self.args), 1)
        self.assertTrue(all(t.status == "exhausted" for t in self.service.snapshot.targets))

    def test_pause_during_result_query_does_not_cancel_finished_process(self):
        release = Event()
        probe = ResultQueryProbe()
        observations = []
        outcome = self.batch_query.return_value
        def query(*args, **kwargs):
            probe.ready.emit()
            if not release.wait(2):
                raise TimeoutError("result query test handshake timed out")
            return outcome
        def request_during_query():
            try:
                schedule = self.service._worker.rest_schedule
                observations.append((schedule.phase.endswith(":finalize"), schedule.active_since is not None,
                                     schedule._request(True), self.service._worker._cancel.is_set()))
            finally:
                release.set()
        probe.ready.connect(request_during_query, Qt.QueuedConnection)
        self.batch_query.side_effect = query
        self.options["rest_enabled"] = True
        try:
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        finally:
            release.set()
        self.assertEqual(observations, [(True, True, True, False)], self.messages)
        self.assertEqual(len(self.args), 1)
        self.assertTrue(all(t.status == "exhausted" for t in self.service.snapshot.targets), self.messages)
        self.assertFalse([text for text, level in self.messages if level == "error"])

    def test_workspace_metadata_bound_retains_checkpoint(self):
        checkpoint = self.cancel_with_checkpoint()
        pool = BatchWorkspaces(self.root, str(self.root / "fake.exe"), lambda *args: None)
        with patch.object(BatchWorkspaces, "MAX_METADATA_BYTES", 1):
            with self.assertRaises(ValueError):
                pool.recover()
        self.assertTrue(checkpoint.exists())

    def test_incomplete_workspace_not_replaced_by_other_source(self):
        session, plans = self.make_session()
        checkpoint = session.folder / ("batch-" + "a" * 16 + ".restore")
        checkpoint.write_bytes(b"saved progress")
        pairs = list(zip(self.service.snapshot.targets, plans))
        with self.assertRaises(ValueError):
            session.prepare(pairs, str(self.root / "other.txt"))
        pool = BatchWorkspaces(self.root, plans[0].exe, lambda *args: None)
        pool.recover()
        other = pool.acquire()
        self.assertNotEqual(other.folder, session.folder)
        other.prepare(pairs, str(self.root / "other.txt"))
        self.assertEqual(checkpoint.read_bytes(), b"saved progress")

    def test_wait_status_distinguishes_dictionary_and_preset(self):
        second, third = self.root / "second.txt", self.root / "third.txt"
        second.write_bytes(b"wrongpassword\n")
        third.write_bytes(b"wrongpassword\n")
        self.options.update(selected_dictionary_presets=["p1", "p2"], dictionary_presets=[
            {"id": "p1", "name": "First", "dictionaries": [*self.options["dictionaries"], {"path": str(second), "enabled": True}]},
            {"id": "p2", "name": "Second", "dictionaries": [{"path": str(third), "enabled": True}]}])
        seen = []
        self.service.snapshotChanged.connect(lambda s: seen.extend(t.progress.title for t in s.targets if t.status == "waiting"))
        with patch.object(BatchWorkspaces, "MAX_BATCH", 1):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertIn("等待下一字典", seen)
        self.assertIn("等待下一轮", seen)
        self.assertIn("等待本轮结束", seen)
        self.assertEqual(len(self.args), 6)
        self.assertTrue(all(t.status == "exhausted" for t in self.service.snapshot.targets))
