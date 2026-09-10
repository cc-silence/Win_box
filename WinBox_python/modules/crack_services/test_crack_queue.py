"""真实 Qt 服务队列回归；外部进程全部替换为 fake，不处理用户数据。"""

import io
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from .crack_service import CrackService, _CrackQueueWorker
from .hashcat_runner import HashcatRunner
from .models import CrackTarget
from .device_probe import probe_hashcat, runtime_error_hint


class FakeOutput:
    """模拟驱动静默阻塞，只有所属进程退出才关闭输出。"""

    def __init__(self, ended):
        self.ended = ended
        self.closed = False

    def readline(self):
        if not self.ended.wait(4):
            raise OSError("fake output exceeded test deadline")
        return b""

    def close(self):
        self.closed = True


class FakeProcess:
    """模拟普通退出或忽略 q 的进程，记录强制停止与管道释放。"""

    def __init__(self, hold=False, code=1):
        self.ended = Event()
        self.returncode = None if hold else code
        self.stdin = io.BytesIO()
        self.stdout = FakeOutput(self.ended) if hold else io.BytesIO(b"Status...........: Exhausted\nProgress.........: 1/1\n\n")
        self.killed = False
        if not hold:
            self.ended.set()

    def poll(self):
        return self.returncode

    def wait(self, timeout):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("fake", timeout)
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9
        self.ended.set()


class CrackQueueTests(unittest.TestCase):
    """从 start_async 到终局实际跑完整队列和 Qt 主线程回调。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ("fake.exe", "input.22000", "dict.txt"):
            (self.root / name).write_text("synthetic fixture", encoding="utf-8")
        self.service = CrackService()
        self.service.work_dir = lambda: self.root
        self.service._run_after_action = Mock()
        self.service.snapshot = replace(self.service.snapshot, targets=(CrackTarget(
            hash_file=str(self.root / "input.22000"), source="synthetic.cap", ssid="fixture", selected=True),))
        self.options = {"hashcat_path": str(self.root / "fake.exe"),
                        "dictionaries": [{"path": str(self.root / "dict.txt"), "enabled": True}],
                        "compute_mode": "gpu", "gpu_device": "2", "after_action": "shutdown"}
        self.states = []
        self.threads = []
        self.service.snapshotChanged.connect(self.record)
        self.processes = []
        self.args = []
        self.factory = lambda: FakeProcess()
        patch("modules.crack_services.hashcat_runner.subprocess_creationflags", return_value=0).start()
        self.popen = patch("modules.crack_services.hashcat_runner.subprocess.Popen", side_effect=self.spawn).start()
        self.query = patch("modules.crack_services.hashcat_runner.subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"")).start()
        self.addCleanup(patch.stopall)

    def record(self, snapshot):
        self.states.append(snapshot.task_state)
        self.threads.append(get_ident())

    def tearDown(self):
        self.service.shutdown()
        self.service.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def spawn(self, args, **kwargs):
        self.args.append(args)
        process = self.factory()
        self.processes.append(process)
        return process

    def finish(self):
        loop = QEventLoop()
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        self.service.activityChanged.connect(loop.quit)
        deadline.start(4000)
        if self.service.is_busy:
            loop.exec()
        self.service.activityChanged.disconnect(loop.quit)
        deadline.stop()
        self.assertFalse(self.service.is_busy, self.states)
        self.assertIsNone(self.service._worker)
        self.assertEqual(set(self.threads), {get_ident()})
        for process in self.processes:
            self.assertIsNotNone(process.poll())
            self.assertTrue(process.stdin.closed)
            self.assertTrue(process.stdout.closed)

    def test_normal_queue_and_device_plan(self):
        self.two_targets()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertIn("running", self.states)
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["exhausted", "exhausted"])
        self.service._run_after_action.assert_called_once()
        self.assertEqual(len(self.args), 2)
        for args in self.args:
            self.assertNotIn("--restore", args)
            self.assertEqual(args[args.index("-d") + 1], "2")
            self.assertEqual(Path(args[args.index("--restore-file-path") + 1]).suffix, ".restore")

    def test_cpu_mode_reaches_process(self):
        self.options.update(compute_mode="cpu", cpu_threads=0)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.args[0][self.args[0].index("-D") + 1], "1")
        self.assertNotIn("-d", self.args[0])

    def test_popen_failure_leaves_starting(self):
        self.popen.side_effect = OSError("fake launch denied")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertIn("fake launch denied", self.service.snapshot.last_error)
        self.service._run_after_action.assert_not_called()

    def test_plan_exception_always_finishes(self):
        with patch.object(_CrackQueueWorker, "_build_plan", side_effect=NameError("fake plan failure")):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertIn("fake plan failure", self.service.snapshot.last_error)
        self.service._run_after_action.assert_not_called()

    def test_thread_start_failure(self):
        with patch.object(_CrackQueueWorker, "start", side_effect=RuntimeError("fake thread failure")):
            self.assertFalse(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.service._run_after_action.assert_not_called()

    def test_cancel_during_starting(self):
        gate = Event()
        build = _CrackQueueWorker._build_plan

        def blocked(worker, target, index):
            if not gate.wait(2):
                raise TimeoutError("fake plan gate")
            return build(worker, target, index)

        with patch.object(_CrackQueueWorker, "_build_plan", blocked):
            self.assertTrue(self.service.start_async(self.options))
            self.assertEqual(self.service.snapshot.task_state, "starting")
            self.assertTrue(self.service.stop_async())
            gate.set()
            self.finish()
        self.assertIn("stopping", self.states)
        self.assertEqual(self.service.snapshot.task_state, "idle")
        self.assertEqual(self.service.snapshot.targets[0].status, "pending")
        self.popen.assert_not_called()
        self.service._run_after_action.assert_not_called()

    def test_cancel_from_first_starting_notification(self):
        accepted = []

        def cancel_immediately(snapshot):
            if snapshot.task_state == "starting":
                accepted.append(self.service.stop_async())

        self.service.snapshotChanged.connect(cancel_immediately)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(accepted, [True])
        self.popen.assert_not_called()
        self.service._run_after_action.assert_not_called()

    def test_shutdown_in_terminal_notice_blocks_after_action(self):
        self.service.taskFinishedNotice.connect(lambda *_: self.service.shutdown())
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.service._run_after_action.assert_not_called()

    def test_stopping_ignores_inflight_progress(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="stopping")
        previous = self.service.snapshot
        self.service._on_progress({"title": "late output"})
        self.assertIs(self.service.snapshot, previous)

    def test_silent_process_cancel_kills_and_cleans(self):
        self.factory = lambda: FakeProcess(hold=True)
        def stop_when_running(snapshot):
            if snapshot.task_state == "running":
                self.service.stop_async()
        self.service.snapshotChanged.connect(stop_when_running)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertTrue(self.processes[0].killed)
        self.assertIn("stopping", self.states)
        self.service._run_after_action.assert_not_called()

    def test_silent_startup_timeout(self):
        self.factory = lambda: FakeProcess(hold=True)
        with patch.object(HashcatRunner, "STARTUP_TIMEOUT", 0.01):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertTrue(self.processes[0].killed)
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.service._run_after_action.assert_not_called()

    def test_query_error_is_failure(self):
        self.query.return_value = subprocess.CompletedProcess([], 9, b"")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertIn("9", self.service.snapshot.last_error)
        self.service._run_after_action.assert_not_called()

    def test_cracked_exit_without_result_is_failure(self):
        self.factory = lambda: FakeProcess(code=0)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertEqual(self.service.snapshot.found_count, 0)
        self.service._run_after_action.assert_not_called()

    def test_malformed_result_is_failure(self):
        self.query.return_value = subprocess.CompletedProcess([], 0, b"invalid result")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertEqual(self.service.snapshot.found_count, 0)
        self.service._run_after_action.assert_not_called()

    def test_parser_exception_cleans_live_process(self):
        self.factory = lambda: FakeProcess(hold=True)
        with patch.object(HashcatRunner, "_drain", side_effect=ValueError("fake parser failure")):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertTrue(self.processes[0].killed)
        self.assertIn("fake parser failure", self.service.snapshot.last_error)
        self.service._run_after_action.assert_not_called()

    def test_partial_success_then_failure_blocks_after_action(self):
        self.two_targets()
        self.options["output_dir"] = str(self.root / "output")
        self.query.return_value = subprocess.CompletedProcess([], 0, b"synthetic-password".hex().encode())
        codes = iter((0, 2))
        self.factory = lambda: FakeProcess(code=next(codes))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["cracked", "failed"])
        result = Path(self.service.snapshot.targets[0].result_file)
        self.assertTrue(result.is_relative_to(self.root))
        self.assertIn("synthetic-password", result.read_text(encoding="utf-8"))
        self.service._run_after_action.assert_not_called()

    def test_missing_runtime_stops_queue_with_full_diagnostic(self):
        self.two_targets()
        diagnostic = "ATTENTION! No OpenCL, HIP or CUDA compatible platform found."
        output = ("Initializing bridges...Initializing backend runtimes..." + diagnostic
                  + "\nYou are probably missing the OpenCL, CUDA or HIP runtime installation.\n")

        def failed_process():
            process = FakeProcess(code=4294967295)
            process.stdout = io.BytesIO(output.encode("utf-8"))
            return process

        self.factory = failed_process
        messages = []
        self.service.messageGenerated.connect(lambda text, _level: messages.append(text))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["failed", "pending"])
        error = self.service.snapshot.last_error
        for expected in ("4294967295", "CPU OpenCL", "虚拟机", diagnostic, "runtime installation",
                         runtime_error_hint(diagnostic)):
            self.assertIn(expected, error)
        self.assertTrue(any("剩余 1 个目标尚未开始" in text for text in messages))
        self.query.assert_not_called()
        self.service._run_after_action.assert_not_called()

    def test_probe_missing_runtime_preserves_exit_and_output(self):
        output = "ATTENTION! No OpenCL, HIP or CUDA compatible platform found.\nRuntime diagnostic tail"
        with patch("modules.crack_services.device_probe._run_capture", side_effect=[
                (0, "v7.1.2"), (4294967295, output)]):
            version, devices, warnings = probe_hashcat(self.root / "fake.exe")
        self.assertEqual(version, "7.1.2")
        self.assertFalse(devices)
        for expected in ("未发现任何可用的 OpenCL/HIP/CUDA 计算平台", "此报错不是握手包或字典错误",
                         "CPU 模式也需要兼容的 CPU OpenCL 运行时", "如果在 VMware 虚拟机中运行",
                         "通常不提供 CUDA/HIP 计算能力", "宿主机有显卡不等于虚拟机内可用",
                         "真正受支持的显卡透传", "或改在宿主机运行", "虚拟机仍可测试界面和文件导入",
                         "具备兼容且能被 hashcat 检测到的 CPU OpenCL 运行时后，也可进行 CPU 计算"):
            self.assertIn(expected, warnings[0])
        self.assertIn("4294967295", warnings[1])
        self.assertIn(output, warnings[1])

    def test_unknown_error_is_not_misclassified_or_truncated(self):
        output = "ERROR: " + "synthetic diagnostic " * 15
        self.assertEqual(runtime_error_hint(output), "")
        runner = HashcatRunner(None)
        runner._recent_lines = [output]
        self.assertEqual(runner._error_hint(), output.strip())

    def test_write_error_blocks_after_action(self):
        self.query.return_value = subprocess.CompletedProcess([], 0, b"synthetic-password".hex().encode())
        with patch.object(self.service, "_write_password_file", side_effect=OSError("fake disk denied")):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertEqual(self.service.snapshot.found_count, 0)
        self.assertEqual(self.service.snapshot.targets[0].status, "failed")
        self.assertIn("fake disk denied", self.service.snapshot.last_error)
        self.service._run_after_action.assert_not_called()

    def test_existing_restore_uses_restore_only(self):
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        restore = Path(self.args[0][self.args[0].index("--restore-file-path") + 1])
        restore.write_bytes(b"synthetic restore fixture")
        self.service.reset_targets((0,))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertIn("--restore", self.args[-1])
        self.assertNotIn("-a", self.args[-1])
        self.assertNotIn(str(self.root / "input.22000"), self.args[-1])

    def two_targets(self):
        """两个文件具有独立身份，避免用重复对象掩盖回调定位错误。"""
        second = self.root / "second.22000"
        second.write_text("synthetic fixture", encoding="ascii")
        first = self.service.snapshot.targets[0]
        self.service.snapshot = replace(self.service.snapshot, targets=(first, replace(first, hash_file=str(second))))

    def test_only_checked_and_second_run_without_restore(self):
        self.two_targets()
        self.service.set_target_selected(self.service.snapshot.targets[0].hash_file, False)
        for _ in range(2):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            self.assertEqual(self.service.snapshot.targets[0].status, "pending")
            self.service.reset_targets((1,))
        self.assertEqual(len(self.args), 2)
        self.assertTrue(all("--restore" not in args for args in self.args))
        self.assertEqual(len(list(self.root.rglob("*.log"))), 2)

    def test_no_checked_target_rejected(self):
        self.service.set_target_selected(self.service.snapshot.targets[0].hash_file, False)
        messages = []
        self.service.messageGenerated.connect(lambda text, _level: messages.append(text))
        self.assertFalse(self.service.start_async(self.options))
        self.assertIn("没有勾选目标", messages[-1])
        self.popen.assert_not_called()

    def test_cpu_backend_filter_and_final_error(self):
        self.options["compute_mode"] = "cpu"
        raw = b"Failed to initialize NVIDIA RTC library\nFalling back to OpenCL\nNo devices found/left.\n"
        def failed():
            process = FakeProcess(code=-1)
            process.stdout = io.BytesIO(raw)
            return process
        self.factory = failed
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        for flag in ("--backend-ignore-cuda", "--backend-ignore-hip"):
            self.assertIn(flag, self.args[0])
        self.assertIn("CPU OpenCL", self.service.snapshot.last_error)
        self.assertIn("No devices found/left", self.service.snapshot.last_error)
        self.assertEqual(next(self.root.rglob("*.log")).read_bytes(), raw)

    def test_hex_show_preserves_colons_and_spaces(self):
        password = " space:password "
        self.query.return_value = subprocess.CompletedProcess([], 0, password.encode().hex().encode())
        with patch.object(self.service, "_write_password_file", return_value="synthetic-result") as write:
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(write.call_args.args[1], password)
        self.assertIn("--outfile-format", self.query.call_args.args[0])

    def test_changed_dictionary_does_not_restore_old_offset(self):
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        restore = Path(self.args[-1][self.args[-1].index("--restore-file-path") + 1])
        restore.write_bytes(b"synthetic checkpoint")
        (self.root / "dict.txt").write_text("changed dictionary content", encoding="ascii")
        self.service.reset_targets((0,))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertNotIn("--restore", self.args[-1])
        self.assertTrue(restore.exists())

    def test_portable_dictionary_reaches_execution(self):
        from modules.config_manager import BASE_DIR
        self.options["dictionaries"] = [{"path": "{APP_DIR}\\bin\\crack_password.txt", "enabled": True}]
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertIn(str(BASE_DIR / "bin" / "crack_password.txt"), self.args[0])

    def test_callbacks_follow_identity_after_snapshot_reorder(self):
        self.two_targets()
        original = self.service.snapshot.targets
        self.service.snapshot = replace(self.service.snapshot, targets=original[::-1])
        self.service._on_target_started(original[0].hash_file)
        self.assertEqual(self.service.snapshot.current_index, 1)
        self.service._on_target_done({"index": 0, "hash_file": original[0].hash_file, "exhausted": True})
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["pending", "exhausted"])

    def test_windows_pipe_pause_does_not_claim_success(self):
        with patch.object(HashcatRunner, "SUPPORTS_PAUSE", False):
            self.assertFalse(self.service.set_paused(True))
            self.assertEqual(self.service.snapshot.task_state, "idle")

    def test_raw_log_keeps_early_lines_and_fallback_is_nonfatal(self):
        raw = b"Failed to initialize NVIDIA RTC library\nFalling back to OpenCL\n" + b"diagnostic\n" * 250
        raw += b"Status...........: Exhausted\nProgress.........: 1/1\n"
        def exhausted():
            process = FakeProcess(code=1)
            process.stdout = io.BytesIO(raw)
            return process
        self.factory = exhausted
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")
        self.assertEqual(next(self.root.rglob("*.log")).read_bytes(), raw)

    def test_log_flush_failure_finishes_queue(self):
        real_open = Path.open
        def open_log(path, *args, **kwargs):
            if path.suffix == ".log":
                log = Mock()
                log.flush.side_effect = OSError("synthetic disk full")
                log.close.side_effect = OSError("synthetic disk full")
                return log
            return real_open(path, *args, **kwargs)
        with patch.object(Path, "open", open_log):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertIn("synthetic disk full", self.service.snapshot.last_error)
        self.service._run_after_action.assert_not_called()


if __name__ == "__main__":
    unittest.main()
