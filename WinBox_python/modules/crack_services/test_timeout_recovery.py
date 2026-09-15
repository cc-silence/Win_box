"""虚拟时钟验证静默恢复，不启动 GPU 或执行电源动作。"""

import io
import queue
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .hashcat_runner import HashcatPlan, HashcatRunner
from .timeout_recovery import TimeoutRecovery
from .test_crack_queue import CrackQueueFixture, FakeProcess


class RecoveryPolicyTests(unittest.TestCase):
    """独立队列策略覆盖次数、诊断目标和取消边界。"""

    def worker(self):
        return SimpleNamespace(_cancel=Event(), _runner=None,
                               progress=SimpleNamespace(emit=Mock()), message=SimpleNamespace(emit=Mock()))

    def test_success_on_second_third_fourth_attempt(self):
        for failures in (1, 2, 3):
            worker = self.worker()
            plan = HashcatPlan(dictionaries=("fixture.txt",))
            factory = Mock(side_effect=[Mock(run=Mock(return_value={"error": "silent", "error_code": "status_timeout"}))
                                       for _ in range(failures)] + [Mock(run=Mock(return_value={"exhausted": True}))])
            result = TimeoutRecovery().run(worker, plan, factory)
            self.assertTrue(result["exhausted"])
            self.assertEqual(result["retry_count"], failures)
            self.assertEqual(factory.call_count, failures + 1)
            self.assertTrue(all(call.args[0].dictionaries == plan.dictionaries and call.args[0].selected_job == 1
                                for call in factory.call_args_list))

    def test_next_timeout_single_attempt_then_stop(self):
        worker = self.worker()
        factory = Mock(return_value=Mock(run=Mock(return_value={"error": "silent", "error_code": "status_timeout"})))
        policy = TimeoutRecovery()
        first = policy.run(worker, HashcatPlan(dictionaries=("fixture.txt",)), factory)
        self.assertEqual(factory.call_count, 4)
        self.assertTrue(policy.continue_queue(first))
        second = policy.run(worker, HashcatPlan(dictionaries=("fixture.txt",)), factory)
        self.assertEqual(factory.call_count, 5)
        self.assertFalse(policy.continue_queue(second))

    def test_next_success_resets_budget(self):
        policy = TimeoutRecovery()
        self.assertTrue(policy.continue_queue({"error": "silent", "error_code": "status_timeout"}))
        self.assertTrue(policy.continue_queue({"exhausted": True}))
        self.assertFalse(policy.checking_next)

    def test_cancel_between_attempts_and_permanent_error(self):
        worker = self.worker()
        worker.progress.emit.side_effect = lambda _: worker._cancel.set()
        factory = Mock(return_value=Mock(run=Mock(return_value={"error": "silent", "error_code": "status_timeout"})))
        self.assertTrue(TimeoutRecovery().run(worker, HashcatPlan(dictionaries=("fixture.txt",)), factory)["cancelled"])
        self.assertEqual(factory.call_count, 1)
        for error in ("temperature", "cleanup"):
            factory = Mock(return_value=Mock(run=Mock(return_value={"error": error, "retry_allowed": False})))
            result = TimeoutRecovery().run(self.worker(), HashcatPlan(dictionaries=("fixture.txt",)), factory)
            self.assertEqual(factory.call_count, 1)
            self.assertFalse(TimeoutRecovery().continue_queue(result))

    def test_function_error_retries_three_times_then_tests_next_once(self):
        worker = self.worker()
        runners = []
        def factory(*args):
            runner = Mock(run=Mock(return_value={"error": "CPU message pair 0x80 unsupported"}))
            if runners:
                runners[-1].request_stop.assert_called_once()
            runners.append(runner)
            return runner
        policy = TimeoutRecovery()
        first = policy.run(worker, HashcatPlan(dictionaries=("fixture.txt",)), factory)
        self.assertEqual(len(runners), 4)
        self.assertEqual(first["retry_count"], 3)
        self.assertTrue(policy.continue_queue(first))
        second = policy.run(worker, HashcatPlan(dictionaries=("fixture.txt",)), factory)
        self.assertEqual(len(runners), 5)
        self.assertFalse(policy.continue_queue(second))
        self.assertFalse(worker._cancel.is_set())

    def test_cpu_unsupported_skips_retry_and_continues_queue(self):
        worker = self.worker()
        factory = Mock(return_value=Mock(run=Mock(return_value={
            "error": "CPU 后端失败：CPU 第 1 条消息对 0x82 不支持",
            "error_scope": "target", "retry_allowed": False, "unsupported_cpu": True})))
        policy = TimeoutRecovery()
        result = policy.run(worker, HashcatPlan(dictionaries=("fixture.txt",)), factory)
        self.assertEqual(factory.call_count, 1)
        self.assertTrue(result["unsupported_cpu"])
        self.assertFalse(result["stop_queue"])
        self.assertNotIn("自动恢复", result["error"])
        self.assertTrue(policy.continue_queue(result))

    def test_diagnostic_probe_failure_has_no_zero_round_recovery_suffix(self):
        policy = TimeoutRecovery()
        policy.checking_next = True
        factory = Mock(return_value=Mock(run=Mock(return_value={"error": "ordinary"})))
        result = policy.run(self.worker(), HashcatPlan(dictionaries=("fixture.txt",)), factory)
        self.assertIn("ordinary", result["error"])
        self.assertNotIn("自动恢复 0/0", result["error"])

    def test_different_next_error_stops_and_normal_next_resets_budget(self):
        policy = TimeoutRecovery()
        self.assertTrue(policy.continue_queue({"error": "unsupported"}))
        self.assertFalse(policy.continue_queue({"error": "permission"}))
        self.assertTrue(policy.continue_queue({"exhausted": True}))
        factory = Mock(return_value=Mock(run=Mock(return_value={"error": "ordinary error"})))
        policy.run(self.worker(), HashcatPlan(dictionaries=("fixture.txt",)), factory)
        self.assertEqual(factory.call_count, 4)


class RuntimeRecoveryTests(CrackQueueFixture):
    """真实执行器与服务使用脚本输出队列；时钟跳转代替等待 120 秒。"""

    def scripted_run(self, chunks, on_quit=None, cleanup_error=False):
        now = [0.0]
        process = FakeProcess(hold=True)
        keys = []
        def write(raw):
            keys.append(raw)
            if raw == b"q":
                process.returncode = 2
                process.ended.set()
                if on_quit:
                    on_quit()
        process.stdin = Mock(write=Mock(side_effect=write))
        self.popen.side_effect = lambda *a, **k: process
        plan = HashcatPlan(exe=str(self.root / "fake.exe"), hash_file=str(self.root / "input.22000"),
                           dictionaries=(str(self.root / "dict.txt"),), session_dir=self.root,
                           potfile=self.root / "test.potfile")
        runner = HashcatRunner(plan)
        self.runner = runner
        steps = iter(chunks)
        def get(timeout):
            try:
                moment, value = next(steps)
            except StopIteration:
                self.assertIsNotNone(process.returncode, "script ended before process exit")
                return None
            now[0] = moment
            if callable(value):
                value(runner)
                raise queue.Empty
            if value is queue.Empty:
                raise queue.Empty
            return value
        box = Mock(get=Mock(side_effect=get))
        thread = Mock(is_alive=Mock(return_value=cleanup_error))
        with patch("queue.Queue", return_value=box), patch("threading.Thread", return_value=thread), \
                patch("modules.crack_services.hashcat_runner.time", SimpleNamespace(monotonic=lambda: now[0])), \
                patch("modules.crack_services.hashcat_runner.FailureDiagnostic.save", return_value="test-diagnostic.log"):
            result = runner.run()
        return result, keys, process

    def test_runtime_timeout_quits_and_preserves_checkpoint(self):
        def checkpoint():
            (self.root / "checkpoint-written").write_bytes(b"safe")
        result, keys, process = self.scripted_run([
            (0, b"Status...........: Running\nProgress.........: 37158912/100000000\n"),
            (120, queue.Empty), (120, None)], checkpoint)
        self.assertEqual(result["error_code"], "status_timeout")
        self.assertEqual(keys, [b"q"])
        self.assertFalse(process.killed)
        self.assertTrue((self.root / "checkpoint-written").exists())
        self.assertIsNone(self.runner._process)
        self.assertIsNone(self.runner._pump)

    def test_unrecognized_output_quits_before_retry_and_reports_clock_evidence(self):
        def checkpoint():
            (self.root / "saved-before-retry").write_bytes(b"safe")
        result, keys, process = self.scripted_run([(0, b"Status...........: Running\n"),
            (120, b"unrecognized output\n"), (120, None)], checkpoint)
        self.assertTrue(result["error"])
        self.assertIn("距有效状态=120.000s", result["error"])
        self.assertEqual(keys, [b"q"])
        self.assertFalse(process.killed)
        self.assertTrue((self.root / "saved-before-retry").exists())

    def test_queue_keeps_found_password_and_reports_failed_jobs_without_double_count(self):
        original = self.service.snapshot.targets[0]
        self.service._write_password_file = Mock(return_value=str(self.root / "result.txt"))
        notices = []
        self.service.taskFinishedNotice.connect(lambda _title, message: notices.append(message))
        self.service._last_options = {}
        self.service._on_target_done({"target_id": original.target_id, "cracked": True,
                                     "password": "fixture-password", "failed_jobs": ("dictionary failed",)})
        self.service._on_queue_done({"failed": 0, "cracked": 1, "failed_jobs": ("dictionary failed",)})
        self.assertEqual(self.service._final_passwords[original.target_id], "fixture-password")
        self.assertIn("跑出 1 个，失败 0 个", notices[-1])
        self.assertIn("1 个工作项", notices[-1])
        self.service._run_after_action.assert_not_called()

    def test_regular_fragmented_transcript_and_metrics_heartbeat(self):
        steps = [(0, b"hashcat (v7.1.2)\nCUDA API (CUDA 13.2)\n"
                      b"* Device #1: NVIDIA GeForce RTX 5060 Ti, 14000/16384 MB\n"
                      b"Dictionary cache hit:\n* Words: 100000000\n* Bytes: 1000000000\n")]
        for second in range(1, 66, 2):
            steps += [(second, b"\x1b[32mStatus...........: Running\x1b[0"),
                      (second, b"m\r\nSpeed.#1.........: 575.6 kH/s\nHardware.Mon.#1..: Temp: 46c Util: 32%\n")]
        steps += [(65, b"Progress.........: 37158912/100000000 (37.16%)\n"),
                  (180, b"Speed.#1.........: 575.6 kH/s\n"),
                  (299, lambda runner: runner.request_stop()), (299, None)]
        result, keys, _ = self.scripted_run(steps)
        self.assertTrue(result["cancelled"])
        self.assertEqual(keys, [b"q"])

    def test_startup_preparation_parser_and_permanent_fault_not_recoverable(self):
        for raw in (b"Initializing backend runtimes...\n", b"Dictionary cache building x: 5 bytes (1%)\n",
                    b"Status...........: Running\nERROR: out of memory\n"):
            result, _, _ = self.scripted_run([(0, raw), (120, queue.Empty)])
            self.assertTrue(result["error"])
            self.assertNotIn("error_code", result)
        result, _, _ = self.scripted_run([(0, b"Status...........: Running\n"), (120, b"unrecognized output\n")])
        self.assertNotIn("error_code", result)

    def test_pause_and_cancel_override_timeout(self):
        result, keys, _ = self.scripted_run([(0, b"Status...........: Paused\n"),
            (500, queue.Empty), (1000, lambda runner: runner.request_stop()), (1000, None)])
        self.assertTrue(result["cancelled"])
        self.assertEqual(keys, [b"q"])
        result, keys, _ = self.scripted_run([(0, b"Status...........: Running\n"),
            (120, queue.Empty), (120, lambda runner: runner.request_stop()), (120, None)])
        self.assertTrue(result["cancelled"])
        self.assertEqual(keys, [b"q"])

    def test_cleanup_failure_removes_recoverable_code(self):
        result, _, _ = self.scripted_run([(0, b"Status...........: Running\n"),
            (120, queue.Empty), (120, None)], cleanup_error=True)
        self.assertTrue(result["error"])
        self.assertNotIn("error_code", result)
        self.assertIs(result["retry_allowed"], False)

    def test_queue_counts_targets_and_blocks_after_action(self):
        self.two_targets()
        first, second = self.service.snapshot.targets
        third = replace(second, target_id="third", hash_file=str(self.root / "third.22000"))
        Path(third.hash_file).write_bytes(b"synthetic")
        self.service.snapshot = replace(self.service.snapshot, targets=(first, second, third))
        calls = []
        def run(runner):
            calls.append(runner.plan.hash_file)
            return {"error": "silent", "error_code": "status_timeout"}
        with patch.object(HashcatRunner, "run", run):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(calls, [first.hash_file] * 4 + [second.hash_file])
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["failed", "failed", "pending"])
        self.service._run_after_action.assert_not_called()

    def test_real_cpu_unsupported_pair_skips_without_retry_and_continues(self):
        from .native_cpu_runner import NativeCpuRunner
        from .test_native_cpu import fixture
        self.two_targets()
        first, second = self.service.snapshot.targets
        third = replace(second, target_id="third", hash_file=str(self.root / "third.22000"))
        original_run = NativeCpuRunner.run
        self.options.update(compute_mode="cpu", cpu_threads=1)
        for next_fails in (False, True):
            with self.subTest(next_fails=next_fails):
                self.service.snapshot = replace(self.service.snapshot, targets=(first, second, third))
                Path(first.hash_file).write_text(fixture(version=2, pair=0x80), encoding="ascii")
                Path(second.hash_file).write_text(fixture(version=2, pair=0x80 if next_fails else 0), encoding="ascii")
                Path(third.hash_file).write_text(fixture(), encoding="ascii")
                calls = []
                def run(runner):
                    calls.append(runner.plan.hash_file)
                    return original_run(runner)
                with patch.object(NativeCpuRunner, "run", run):
                    self.assertTrue(self.service.start_async(self.options))
                    self.finish()
                self.assertEqual(calls, [first.hash_file, second.hash_file, third.hash_file])
                self.assertEqual([t.status for t in self.service.snapshot.targets],
                                 ["failed", "failed", "exhausted"] if next_fails else ["failed", "exhausted", "exhausted"])
                self.service._run_after_action.assert_not_called()

    def test_thermal_abort_explicitly_prevents_retry(self):
        result, _, _ = self.scripted_run([(0, b"Status...........: Running\nWatchdog: Temperature abort triggered\n"),
                                         (120, queue.Empty)])
        self.assertIs(result["retry_allowed"], False)
        self.assertFalse(TimeoutRecovery().continue_queue(result))
