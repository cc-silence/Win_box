"""恢复执行链回归：虚拟时钟、合成进程和临时检查点，不启动 GPU。"""

import io
import queue
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .crack_service import _CrackQueueWorker
from .hashcat_runner import HashcatRunner
from .test_crack_queue import CrackQueueFixture, FakeProcess
from .timeout_recovery import TimeoutRecovery


class RecoveryExecutionTests(CrackQueueFixture):
    """真实运行器跨字典重启、队列终局及恢复进度的定向检查。"""

    def test_checkpoint_restore_skips_completed_dictionary_and_closes_before_spawn(self):
        second = self.root / "large.txt"
        second.write_bytes(b"synthetic second dictionary")
        self.options["dictionaries"].append({"path": str(second), "enabled": True})
        worker = _CrackQueueWorker(self.service, str(self.root / "fake.exe"), (0,),
                                   [str(self.root / "dict.txt"), str(second)], "", self.options)
        plan = worker._build_plan(self.service.snapshot.targets[0], 0)
        now = [0.0]
        active_steps = [None]
        keys = []
        pumps = []
        events = []
        worker.progress.connect(events.append)

        def spawn(args, **kwargs):
            for previous in self.processes:
                self.assertIsNotNone(previous.poll())
                self.assertTrue(previous.stdout.closed)
                self.assertTrue(previous.stdin.closed)
                previous.close.assert_called_once()
            for pump in pumps:
                pump.join.assert_called_once()
            process = self.spawn(args, **kwargs)
            process.pid = 100 + len(self.args)
            process.close_console = Mock()
            process.close = Mock()
            if len(self.args) == 2:
                process.returncode = None
                restore = Path(args[args.index("--restore-file-path") + 1])

                class Input(io.BytesIO):
                    def write(stream, raw):
                        keys.append(raw)
                        if raw == b"q":
                            restore.write_bytes(b"synthetic safe checkpoint")
                            process.returncode = 2
                        return super().write(raw)

                process.stdin = Input()
                active_steps[0] = iter([(0, b"Status...........: Running\nProgress.........: 37158912/100000000\n"),
                                        (120, queue.Empty), (120, b"Status...........: Aborted\n"), (120, None)])
            else:
                active_steps[0] = iter([(now[0], b"Status...........: Exhausted\nProgress.........: 1/1\n"),
                                        (now[0], None)])
            return process

        def get(timeout):
            moment, value = next(active_steps[0])
            now[0] = moment
            if value is queue.Empty:
                raise queue.Empty
            return value

        def thread(**kwargs):
            pump = Mock(is_alive=Mock(return_value=False))
            pumps.append(pump)
            return pump

        self.popen.side_effect = spawn
        with patch("queue.Queue", return_value=Mock(get=get)), patch("threading.Thread", side_effect=thread), \
                patch("modules.crack_services.hashcat_runner.time", SimpleNamespace(monotonic=lambda: now[0])), \
                patch("modules.crack_services.hashcat_runner.FailureDiagnostic.save", return_value="synthetic.log"):
            result = TimeoutRecovery().run(worker, plan, HashcatRunner)
        self.assertTrue(result["exhausted"])
        self.assertEqual(result["retry_count"], 1)
        self.assertEqual(len(self.args), 3)
        self.assertEqual(keys, [b"q"])
        self.assertIn("--restore", self.args[2])
        for option in ("--session", "--restore-file-path"):
            self.assertEqual(self.args[1][self.args[1].index(option) + 1], self.args[2][self.args[2].index(option) + 1])
        self.assertEqual(len(list(plan.session_dir.glob("dictionary-*.exhausted"))), 2)
        self.assertFalse(worker._cancel.is_set())
        self.assertIsNone(worker._runner)
        self.assertTrue(any(p.get("event") == "retry" for p in events))

    def test_recovery_retains_progress_until_restored_counter(self):
        service = self.service
        service.snapshot = replace(service.snapshot, task_state="running")
        service._on_target_started(service.snapshot.targets[0].target_id)
        service._on_progress({"phase_id": "job:compute", "current": 37158912, "total": 100000000,
                              "counter_unit": "hashes", "job_index": 2})
        for payload in ({"event": "retry", "phase_id": "job:recovery", "title": "recover 1/3"},
                        {"event": "retry", "phase_id": "recovery", "title": "recover 1/3"},
                        {"phase_id": "job:startup", "indeterminate": True},
                        {"phase_id": "job:prepare", "current": 1, "total": 10000, "counter_unit": "bytes"}):
            service._on_progress(payload)
            self.assertEqual(service.snapshot.targets[0].progress.current, 37158912)
            self.assertEqual(service.snapshot.progress.total, 100000000)
            self.assertEqual(service.snapshot.targets[0].status, "running")
        service._on_progress({"phase_id": "job:compute", "current": 36000000, "total": 100000000})
        self.assertEqual(service.snapshot.progress.current, 36000000)
        self.assertFalse(service._recovering_progress)

    def test_next_success_continues_queue_but_previous_failure_blocks_countdown(self):
        self.two_targets()
        first, second = self.service.snapshot.targets
        third = replace(second, target_id="third", hash_file=str(self.root / "third.22000"))
        Path(third.hash_file).write_bytes(b"synthetic")
        self.service.snapshot = replace(self.service.snapshot, targets=(first, second, third))
        calls = []

        def run(runner):
            calls.append(runner.plan.hash_file)
            return ({"error": "silent", "error_code": "status_timeout"} if runner.plan.hash_file == first.hash_file
                    else {"exhausted": True})

        with patch.object(HashcatRunner, "run", run):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(calls, [first.hash_file] * 4 + [second.hash_file, third.hash_file])
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["failed", "exhausted", "exhausted"])
        self.service._run_after_action.assert_not_called()

    def test_recovered_target_emits_only_one_final_result(self):
        runs = [0]
        observed = []
        self.service.targetsChanged.connect(lambda: observed.append(self.service.snapshot.targets[0].status))

        def run(runner):
            runs[0] += 1
            return ({"error": "silent", "error_code": "status_timeout"} if runs[0] < 4 else {"exhausted": True})

        with patch.object(HashcatRunner, "run", run):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(runs[0], 4)
        self.assertEqual(observed, ["exhausted"])
        self.assertEqual(self.service.snapshot.targets[0].attempt, 0)
        self.service._run_after_action.assert_called_once()


class RuntimeBoundaryTests(unittest.TestCase):
    """控制状态确认时刻；每个输入片段只消费一次。"""

    def drain(self, steps):
        now = [0.0]
        runner = HashcatRunner(None)
        runner._process = FakeProcess(hold=True)
        runner._recent_lines = []
        runner._job_phase = "job"
        runner._job_index = runner._job_total = 1
        runner._maybe_emit = Mock()
        runner._progress = Mock()
        runner._write_stdin = Mock(return_value=True)
        script = iter(steps)

        def get(timeout):
            moment, value = next(script)
            now[0] = moment
            if callable(value):
                value(runner)
                raise queue.Empty
            if value is queue.Empty:
                raise queue.Empty
            return value

        with patch("queue.Queue", return_value=Mock(get=get)), \
                patch("threading.Thread", return_value=Mock()), \
                patch("modules.crack_services.hashcat_runner.time", SimpleNamespace(monotonic=lambda: now[0])):
            result = runner._drain("synthetic")
        return runner, result

    def test_pause_request_near_deadline_and_resume_after_long_pause(self):
        runner, result = self.drain([
            (0, b"Status...........: Running\n"),
            (119, lambda r: self.assertTrue(r.request_pause(True))),
            (125, b"Status...........: Paused\n"),
            (500, lambda r: self.assertTrue(r.request_pause(False))),
            (501, queue.Empty), (502, b"Status...........: Running\n"),
            (621, queue.Empty), (621, None)])
        self.assertEqual(result, "")
        self.assertEqual([c.args[0] for c in runner._write_stdin.call_args_list], ["p", "r"])
        self.assertFalse(runner._recovery_inhibited)

    def test_resume_ack_reenables_runtime_recovery(self):
        runner, result = self.drain([
            (0, b"Status...........: Paused\n"),
            (500, lambda r: r.request_pause(False)), (501, b"Status...........: Running\n"),
            (621, queue.Empty), (621, None)])
        self.assertTrue(result)
        self.assertTrue(runner._recovering)
        self.assertFalse(runner._stop_event.is_set())

    def test_fatal_device_crc_temperature_faults_never_recover(self):
        for fault in (b"CRC mismatch", b"Device #1 lost", b"cuLaunchKernel(): CUDA_ERROR_LAUNCH_FAILED",
                      b"Permission denied", b"Temperature limit exceeded"):
            with self.subTest(fault=fault), self.assertRaises(TimeoutError):
                self.drain([(0, b"Status...........: Running\n" + fault + b"\n"), (120, queue.Empty)])

    def test_pipe_close_failure_is_not_silently_ignored(self):
        process = SimpleNamespace(stdin=Mock(close=Mock(side_effect=OSError("close failed"))), stdout=Mock())
        with self.assertRaises(OSError):
            HashcatRunner._close_pipes(process)


if __name__ == "__main__":
    unittest.main()
