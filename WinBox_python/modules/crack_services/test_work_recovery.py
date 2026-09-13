"""统一恢复的工作项边界；仅合成输入、临时目录和 fake 执行器。"""

import tempfile
import unittest
from collections import Counter
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .timeout_recovery import TimeoutRecovery
from .hashcat_runner import HashcatPlan
from .native_cpu_runner import NativeCpuRunner
from .dictionary_completion import DictionaryCompletion
from .dictionary_availability import path_key
from .test_native_cpu import fixture


class WorkRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.worker = SimpleNamespace(_cancel=Event(), _runner=None,
            progress=SimpleNamespace(emit=Mock()), message=SimpleNamespace(emit=Mock()))
        self.plan = HashcatPlan(dictionaries=("first.txt", "second.txt", "third.txt"))
        self.calls = []
        self.runners = []

    def factory(self, outcomes):
        def make(plan, progress, message):
            if self.runners:
                self.runners[-1].close.assert_called_once()
            index = plan.selected_job
            self.calls.append(index)
            result = outcomes(index, self.calls.count(index))
            runner = Mock(run=Mock(side_effect=result) if isinstance(result, Exception)
                          else Mock(return_value=dict(result)))
            runner.error_scope = "job"
            self.runners.append(runner)
            return runner
        return make

    def test_exhausted_retry_then_next_success_resets_budget_without_losing_failure(self):
        factory = self.factory(lambda index, attempt: {"error": "previously unknown failure"}
            if index == 1 or (index == 3 and attempt == 1) else {"exhausted": True})
        recovery = TimeoutRecovery()
        result = recovery.run(self.worker, self.plan, factory)
        self.assertEqual(self.calls, [1, 1, 1, 1, 2, 3, 3])
        self.assertEqual(len(result["failed_jobs"]), 1)
        self.assertTrue(result["incomplete"])
        self.assertFalse(result["exhausted"])
        self.assertTrue(recovery.continue_queue(result))
        self.assertFalse(recovery.checking_next)

    def test_next_dictionary_failure_stops_without_nested_retry_budget(self):
        recovery = TimeoutRecovery()
        result = recovery.run(self.worker, self.plan, self.factory(lambda *_: {"error": "failure"}))
        self.assertEqual(self.calls, [1, 1, 1, 1, 2])
        self.assertFalse(recovery.continue_queue(result))
        self.assertEqual(len(result["failed_jobs"]), 2)

    def test_target_input_error_skips_remaining_dictionaries(self):
        recovery = TimeoutRecovery()
        factory = self.factory(lambda *_: {"error": "unsupported target", "error_scope": "target"})
        result = recovery.run(self.worker, self.plan, factory)
        self.assertEqual(self.calls, [1] * 4)
        self.assertTrue(recovery.continue_queue(result))
        result = recovery.run(self.worker, self.plan, factory)
        self.assertEqual(self.calls, [1] * 5)
        self.assertFalse(recovery.continue_queue(result))

    def test_unknown_exception_uses_same_recovery_path(self):
        recovery = TimeoutRecovery()
        result = recovery.run(self.worker, self.plan,
            self.factory(lambda index, attempt: RuntimeError("new exception") if index == 1 and attempt == 1
                         else {"exhausted": True}))
        self.assertEqual(self.calls, [1, 1, 2, 3])
        self.assertFalse(result["failed_jobs"])
        self.assertTrue(result["exhausted"])

    def test_completed_dictionary_does_not_count_as_successful_probe(self):
        recovery = TimeoutRecovery()
        result = recovery.run(self.worker, self.plan,
            self.factory(lambda index, _: {"exhausted": True, "skipped": True} if index == 2 else {"error": "failure"}))
        self.assertEqual(self.calls, [1, 1, 1, 1, 2, 3])
        self.assertFalse(recovery.continue_queue(result))

    def test_cleanup_failure_and_user_cancel_prevent_new_attempt(self):
        recovery = TimeoutRecovery()
        runner = Mock(run=Mock(return_value={"error": "ordinary"}), close=Mock(side_effect=OSError("cleanup")))
        factory = Mock(return_value=runner)
        result = recovery.run(self.worker, self.plan, factory)
        self.assertEqual(factory.call_count, 1)
        self.assertFalse(recovery.continue_queue(result))
        self.worker.progress.emit.side_effect = lambda _: self.worker._cancel.set()
        self.calls.clear()
        result = TimeoutRecovery().run(self.worker, self.plan, self.factory(lambda *_: {"error": "ordinary"}))
        self.assertTrue(result["cancelled"])
        self.assertEqual(self.calls, [1])

    def test_real_cpu_failed_dictionary_then_password_keeps_original_index_and_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target, bad, good = (root / name for name in ("target.22000", "bad.txt", "good.txt"))
            target.write_text(fixture(), encoding="ascii")
            bad.write_bytes(b"$HEX[broken]\n")
            good.write_bytes(b"password\n")
            plan = HashcatPlan(hash_file=str(target), cpu_only=True, cpu_threads=1,
                dictionaries=(str(bad), str(good)), session_dir=root / "session")
            calls = []
            def make(current, progress, message):
                calls.append(current.selected_job)
                return NativeCpuRunner(current, progress, message)
            result = TimeoutRecovery().run(self.worker, plan, make)
            self.assertEqual(Counter(calls), {1: 4, 2: 1})
            self.assertTrue(result["cracked"])
            self.assertEqual(result["password"], "password")
            self.assertEqual(result["found_dictionary"], "good.txt")
            self.assertEqual(len(result["failed_jobs"]), 1)
            self.assertFalse(DictionaryCompletion(plan, (path_key(bad), "")).exists())
            self.assertEqual(bad.read_bytes(), b"$HEX[broken]\n")

    def test_real_cpu_checkpoint_failure_stops_immediately(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target, source = root / "target.22000", root / "dictionary.txt"
            target.write_text(fixture(), encoding="ascii")
            source.write_bytes(b"incorrect\n")
            plan = HashcatPlan(hash_file=str(target), cpu_only=True, cpu_threads=1,
                dictionaries=(str(source),), session_dir=root / "session")
            factory = Mock(side_effect=lambda *args: NativeCpuRunner(*args))
            with patch("modules.crack_services.native_cpu_runner.os.fsync", side_effect=OSError("disk full")):
                result = TimeoutRecovery().run(self.worker, plan, factory)
            self.assertEqual(factory.call_count, 1)
            self.assertTrue(result["stop_queue"])
            self.assertFalse(result["exhausted"])


if __name__ == "__main__":
    unittest.main()
