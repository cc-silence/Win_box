"""真实 Qt 服务队列回归；外部进程全部替换为 fake，不处理用户数据。"""

import io
import os
import subprocess
import tempfile
import unittest
import zipfile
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

    def read1(self, size):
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


class CrackQueueFixture(unittest.TestCase):
    """真实服务和有界 Qt 事件循环夹具，外部进程与电源动作隔离。"""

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
                        "gpu_dictionary_batch": False,
                        "dictionaries": [{"path": str(self.root / "dict.txt"), "enabled": True}],
                        "compute_mode": "gpu", "gpu_device": "2", "after_action": "shutdown"}
        self.states = []
        self.threads = []
        self.service.snapshotChanged.connect(self.record)
        self.processes = []
        self.args = []
        self.factory = lambda: FakeProcess()
        patch("modules.crack_services.hashcat_runner.subprocess_creationflags", return_value=0).start()
        patch("modules.crack_services.hashcat_runner.is_windows", return_value=False).start()
        patch.object(HashcatRunner, "EXIT_TIMEOUT", 0.05).start()
        self.popen = patch("modules.crack_services.hashcat_runner.subprocess.Popen", side_effect=self.spawn).start()
        self.query = patch("modules.crack_services.hashcat_runner.capture_process", return_value=subprocess.CompletedProcess([], 0, b"")).start()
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
        while self.service.is_busy and deadline.isActive():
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

    def two_targets(self):
        """两个文件具有独立身份，避免用重复对象掩盖回调定位错误。"""
        second = self.root / "second.22000"
        second.write_text("synthetic fixture", encoding="ascii")
        first = self.service.snapshot.targets[0]
        self.service.snapshot = replace(self.service.snapshot, targets=(first, replace(first, target_id="second", hash_file=str(second),
            processed=False, status="pending")))


class CrackQueueTests(CrackQueueFixture):
    """从 start_async 到终局实际跑完整队列和 Qt 主线程回调。"""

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

    def lazy_sources(self, mode, hit=False):
        """构造前置文本和后置多成员压缩包，CPU 使用合成已知答案。"""
        from .test_native_cpu import fixture
        (self.root / "input.22000").write_text(fixture(), encoding="ascii")
        (self.root / "dict.txt").write_bytes(b"password\n" if hit else b"incorrect\n")
        archive = self.root / "later.zip"
        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("b.txt", b"incorrect-two\n")
            stream.writestr("a.lst", b"incorrect-one\n")
        self.options.update(compute_mode=mode, cpu_threads=1, auto_open_dir=False, output_dir=str(self.root))
        self.options["dictionaries"] = [{"path": str(path), "enabled": True}
                                        for path in (self.root / "dict.txt", archive)]
        return archive

    def test_early_hit_leaves_later_archive_unopened_cpu_and_gpu(self):
        for mode in ("cpu", "gpu"):
            with self.subTest(mode=mode):
                archive = self.lazy_sources(mode, hit=True)
                self.service.reset_targets((self.service.snapshot.targets[0].target_id,))
                self.query.return_value = subprocess.CompletedProcess([], 0, b"password".hex().encode())
                with patch("modules.crack_services.dictionary_sources._extract", side_effect=AssertionError("unreached archive")):
                    self.assertTrue(self.service.start_async(self.options))
                    self.finish()
                self.assertEqual(self.service.snapshot.targets[0].status, "cracked")
                self.assertEqual(self.service.snapshot.targets[0].found_dictionary, "dict.txt")
                self.assertTrue(archive.is_file())
                self.assertFalse((self.root / "dictionary-cache").exists())

    def test_exhaustion_reaches_archive_and_multiple_targets_reuse_cache(self):
        from .dictionary_sources import _extract
        self.two_targets()
        for mode in ("cpu", "gpu"):
            with self.subTest(mode=mode):
                archive = self.lazy_sources(mode)
                (self.root / "second.22000").write_bytes((self.root / "input.22000").read_bytes())
                self.service.reset_targets(tuple(t.target_id for t in self.service.snapshot.targets))
                observed = []
                def extract(source, cache, cancel, progress):
                    # 前置字典已经执行，才允许到达该来源。
                    if mode == "gpu":
                        self.assertEqual(Path(self.args[-1][-1]).name, "dict.txt")
                    else:
                        self.assertTrue(list(self.root.glob("session-*/cpu-*.json")))
                    paths = _extract(source, cache, cancel, progress)
                    observed.append([(str(path), path.stat().st_mtime_ns) for path in paths])
                    return paths
                with patch("modules.crack_services.dictionary_sources._extract", side_effect=extract), \
                        patch("modules.crack_services.dictionary_sources.zipfile.ZipFile", wraps=zipfile.ZipFile) as opened:
                    self.assertTrue(self.service.start_async(self.options))
                    self.finish()
                self.assertEqual(opened.call_count, 1)
                self.assertEqual(len(observed), 2)
                self.assertEqual(observed[0], observed[1])
                self.assertEqual([Path(path).name for path, _ in observed[0]], ["a.lst", "b.txt"])
                self.assertEqual([t.status for t in self.service.snapshot.targets], ["exhausted", "exhausted"])
                for target in self.service.snapshot.targets:
                    self.assertEqual((target.progress.job_index, target.progress.job_total), (2, 2))
                    self.assertIn("成员 2/2", target.progress.job_text)

    def test_lazy_extraction_cancel_cleans_temporary_and_leaves_targets_pending(self):
        from .dictionary_sources import _extract
        for mode in ("cpu", "gpu"):
            with self.subTest(mode=mode):
                self.lazy_sources(mode)
                self.two_targets()
                self.service.reset_targets(tuple(t.target_id for t in self.service.snapshot.targets))
                self.service._run_after_action.reset_mock()
                def extract(source, cache, cancel, progress):
                    def stop(payload):
                        cancel.set()
                        progress(payload)
                    return _extract(source, cache, cancel, stop)
                with patch("modules.crack_services.dictionary_sources._extract", side_effect=extract):
                    self.assertTrue(self.service.start_async(self.options))
                    self.finish()
                self.assertEqual([t.status for t in self.service.snapshot.targets], ["interrupted", "pending"])
                self.assertFalse(list((self.root / "dictionary-cache").glob("*")))
                self.service._run_after_action.assert_not_called()

    def test_lazy_archive_failure_stops_queue_without_power(self):
        for mode in ("cpu", "gpu"):
            with self.subTest(mode=mode):
                archive = self.lazy_sources(mode)
                archive.write_bytes(b"invalid archive")
                self.two_targets()
                self.service.reset_targets(tuple(t.target_id for t in self.service.snapshot.targets))
                self.service._run_after_action.reset_mock()
                self.assertTrue(self.service.start_async(self.options))
                self.finish()
                self.assertEqual(self.service.snapshot.task_state, "failed")
                self.assertEqual([t.status for t in self.service.snapshot.targets], ["failed", "pending"])
                self.service._run_after_action.assert_not_called()

    def test_cpu_mode_needs_no_process_or_executable(self):
        self.options.update(compute_mode="cpu", cpu_threads=1, hashcat_path="")
        (self.root / "input.22000").write_text(
            "WPA*01*" + "11" * 16 + "*001122334455*66778899aabb*49454545***\n", encoding="ascii")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")
        from modules.platform_services.windows_compute_host import cpu_model_name
        self.assertEqual(self.service.snapshot.progress.hw, cpu_model_name() or "CPU（型号不可用）")
        self.assertEqual(self.service.snapshot.progress.workers, "1")
        self.popen.assert_not_called()
        self.query.assert_not_called()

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
        self.service._run_after_action = CrackService._run_after_action.__get__(self.service)
        self.service.taskFinishedNotice.connect(lambda *_: self.service.shutdown())
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertIsNone(self.service.completion_action.deadline)
        self.assertIsNone(self.service._background_job)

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
        self.assertFalse(list(self.root.rglob("*.exhausted")))
        self.service._run_after_action.assert_not_called()

    def test_cracked_exit_without_result_is_failure(self):
        self.factory = lambda: FakeProcess(code=0)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertEqual(self.service.snapshot.found_count, 0)
        self.assertFalse(list(self.root.rglob("*.exhausted")))
        self.service._run_after_action.assert_not_called()

    def test_malformed_result_is_failure(self):
        self.query.return_value = subprocess.CompletedProcess([], 0, b"invalid result")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertEqual(self.service.snapshot.found_count, 0)
        self.assertFalse(list(self.root.rglob("*.exhausted")))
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
        for expected in ("4294967295", "内置后端", "虚拟机", diagnostic, "runtime installation",
                         runtime_error_hint(diagnostic)):
            self.assertIn(expected, error)
        self.assertTrue(any("剩余 1 个目标尚未开始" in text for text in messages))
        self.query.assert_not_called()
        self.service._run_after_action.assert_not_called()

    def test_probe_missing_runtime_preserves_exit_and_output(self):
        from modules.platform_services.windows_compute_host import WindowsComputeHost
        patch("modules.crack_services.device_probe.probe_windows_compute_host", return_value=WindowsComputeHost()).start()
        output = "ATTENTION! No OpenCL, HIP or CUDA compatible platform found.\nRuntime diagnostic tail"
        with patch("modules.crack_services.device_probe._run_capture", side_effect=[
                (0, "v7.1.2"), (4294967295, output)]):
            version, devices, warnings = probe_hashcat(self.root / "fake.exe")
        self.assertEqual(version, "7.1.2")
        self.assertFalse(devices)
        for expected in ("未发现任何可用的 OpenCL/HIP/CUDA 计算平台", "此报错不是握手包或字典错误",
                         "无需 Hashcat 或 OpenCL", "如果在 VMware 虚拟机中运行",
                         "通常不提供 CUDA/HIP 计算能力", "宿主机有显卡不等于虚拟机内可用",
                         "真正受支持的显卡透传", "或改在宿主机运行", "虚拟机可使用内置 CPU 字典后端"):
            self.assertIn(expected, "\n".join(warnings))
        self.assertIn("4294967295", warnings[-1])
        self.assertIn(output, warnings[-1])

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
        self.assertEqual(self.service.snapshot.found_count, 1)
        self.assertEqual(self.service.snapshot.targets[0].status, "cracked")
        self.assertEqual(self.service.password_for_display(self.service.snapshot.targets[0]), "synthetic-password")
        self.assertIn("fake disk denied", self.service.snapshot.last_error)
        self.service._run_after_action.assert_not_called()

    def test_existing_restore_uses_restore_only(self):
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        restore = Path(self.args[0][self.args[0].index("--restore-file-path") + 1])
        restore.write_bytes(b"synthetic restore fixture")
        self.service.snapshot = replace(self.service.snapshot, targets=(replace(
            self.service.snapshot.targets[0], status="pending"),))
        next(restore.parent.glob("dictionary-*.exhausted")).unlink()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertIn("--restore", self.args[-1])
        self.assertNotIn("-a", self.args[-1])
        self.assertNotIn(str(self.root / "input.22000"), self.args[-1])

    def test_only_checked_and_second_run_without_restore(self):
        self.two_targets()
        self.service.set_target_selected(self.service.snapshot.targets[0].target_id, False)
        for _ in range(2):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            self.assertEqual(self.service.snapshot.targets[0].status, "pending")
            self.service.reset_targets((self.service.snapshot.targets[1].target_id,))
        self.assertEqual(len(self.args), 2)
        self.assertTrue(all("--restore" not in args for args in self.args))
        self.assertFalse(list(self.root.rglob("*.log")))

    def test_no_checked_target_rejected(self):
        self.service.set_target_selected(self.service.snapshot.targets[0].target_id, False)
        messages = []
        self.service.messageGenerated.connect(lambda text, _level: messages.append(text))
        self.assertFalse(self.service.start_async(self.options))
        self.assertIn("没有勾选目标", messages[-1])
        self.popen.assert_not_called()

    def test_cpu_invalid_input_stops_queue_without_gpu_fallback(self):
        self.two_targets()
        self.options["compute_mode"] = "cpu"
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["failed", "pending"])
        self.assertIn("22000", self.service.snapshot.last_error)
        self.popen.assert_not_called()
        self.service._run_after_action.assert_not_called()
        self.assertFalse(list(self.root.rglob("*.log")))

    def test_native_cpu_known_password_reaches_result_contract(self):
        from .test_native_cpu import fixture
        self.options.update(compute_mode="cpu", cpu_threads=2, hashcat_path="", auto_open_dir=False,
                            output_dir=str(self.root))
        for version in (0, 2):
            (self.root / "input.22000").write_text(fixture(version=version), encoding="ascii")
            (self.root / "dict.txt").write_bytes(b"incorrect\npassword\n")
            self.service.reset_targets((self.service.snapshot.targets[0].target_id,))
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            self.assertEqual(self.service.snapshot.targets[0].status, "cracked")
            self.assertEqual(self.service.password_for_display(self.service.snapshot.targets[0]), "password")
            self.assertFalse(self.service._found_passwords)
            self.assertNotIn("password", repr(self.service.saved_targets_snapshot()))
        self.popen.assert_not_called()

    def test_native_cpu_probe_and_benchmark_route_without_hashcat(self):
        options = {"compute_mode": "cpu", "cpu_threads": 1}
        messages = []
        self.service.settingsMessageGenerated.connect(lambda text, _: messages.append(text))
        self.assertTrue(self.service.probe_devices_async("", options))
        self.finish()
        self.assertEqual(self.service.snapshot.devices[0].device_id, "native-cpu")
        self.assertTrue(any("自检通过" in text for text in messages))
        self.assertTrue(self.service.benchmark_async("", options))
        self.finish()
        self.assertTrue(any("Native CPU / OpenSSL (1 workers)" in text for text in messages))
        self.popen.assert_not_called()

    def test_native_cpu_starting_cancel_and_mask_rejection(self):
        self.options.update(compute_mode="cpu", hashcat_path="", mask="?d")
        self.assertFalse(self.service.start_async(self.options))
        self.options["mask"] = ""
        self.service.snapshotChanged.connect(
            lambda snapshot: self.service.stop_async() if snapshot.task_state == "starting" else None)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "pending")
        self.popen.assert_not_called()
        self.service._run_after_action.assert_not_called()

    def test_native_cpu_background_cancel_does_not_publish_success(self):
        started = Event()
        def held(selected, cancel, seconds=2.0):
            started.set()
            if not cancel.wait(2):
                raise TimeoutError("test gate")
            raise InterruptedError("cancelled")
        messages = []
        self.service.settingsMessageGenerated.connect(lambda text, level: messages.append(level))
        with patch("modules.crack_services.native_cpu_runner.benchmark_cpu", side_effect=held):
            self.assertTrue(self.service.benchmark_async("", {"compute_mode": "cpu"}))
            self.assertTrue(started.wait(2))
            self.assertTrue(self.service.stop_async())
            self.finish()
        self.assertEqual(self.service.snapshot.task_state, "idle")
        self.assertFalse(messages)
        self.popen.assert_not_called()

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
        self.service.reset_targets((self.service.snapshot.targets[0].target_id,))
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

    def test_success_has_no_raw_log_and_fallback_is_nonfatal(self):
        raw = b"Failed to initialize NVIDIA RTC library\nFalling back to OpenCL\n" + b"diagnostic\n" * 250
        raw += b"Status...........: Exhausted\nProgress.........: 1/1\n"
        def exhausted():
            process = FakeProcess(code=1)
            process.stdout = io.BytesIO(raw)
            return process
        self.factory = exhausted
        with patch("modules.crack_services.hashcat_runner.FailureDiagnostic.save") as save:
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            save.assert_not_called()
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")
        self.assertFalse(list(self.root.rglob("*.log")))

    def test_failure_retains_early_diagnostics_only_in_temp(self):
        def failed():
            process = FakeProcess(code=2)
            process.stdout = io.BytesIO(b"early initialization diagnostic\n" + b"later diagnostic\n" * 250)
            return process
        self.factory = failed
        with patch("modules.crack_services.crack_logging.tempfile.gettempdir", return_value=str(self.root)):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        logs = list((self.root / "WinBox" / "diagnostics").glob("hashcat-failure-*.log"))
        self.assertEqual(len(logs), 1)
        self.assertIn("early initialization diagnostic", logs[0].read_text(encoding="utf-8"))
        self.assertIn(str(logs[0]), self.service.snapshot.last_error)
        self.assertFalse(list(self.root.glob("session-*/*.log")))

    def test_raw_log_is_not_opened_even_if_log_storage_fails(self):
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
        self.assertEqual(self.service.snapshot.task_state, "idle")
        self.assertFalse(list(self.root.rglob("*.log")))
        self.service._run_after_action.assert_called_once()

    def test_result_persisted_before_modal_notification_and_restart(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        from .state_store import CrackStateStore
        manager = CaptureSettingsManager(self.root / "settings.json")
        manager.save({"crack": {"targets": self.service.saved_targets_snapshot()}})
        self.service.configure_state(manager)
        self.options["output_dir"] = str(self.root / "results")
        self.query.return_value = subprocess.CompletedProcess([], 0, b" fixture:password ".hex().encode())
        seen = []

        def notice(*_):
            # 模态窗口进入嵌套循环之前就必须能从磁盘恢复结果。
            record = CrackStateStore(manager).load()[0]
            seen.append((record["status"], CaptureSettingsManager.resolve_path(record["result_file"]).is_file()))
            self.service.shutdown()

        self.service.passwordFound.connect(notice)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(seen, [("cracked", True)])
        Path(self.service.snapshot.targets[0].result_file).unlink()
        restarted = CrackService()
        restarted.configure_state(manager)
        self.assertEqual(restarted.password_for_display(restarted.snapshot.targets[0]), " fixture:password ")
        self.assertIn("fixture:password", restarted._state_store.path.read_text(encoding="utf-8"))
        self.assertNotIn("fixture:password", repr(restarted.saved_targets_snapshot()))
        restarted.deleteLater()
        self.service._run_after_action.assert_not_called()

    def test_each_target_keeps_terminal_progress_without_page(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        self.two_targets()
        manager = CaptureSettingsManager(self.root / "settings.json")
        self.service.configure_state(manager)
        serial = iter((3, 7))
        def output():
            process = FakeProcess()
            value = next(serial)
            process.stdout = io.BytesIO(f"Status...........: Exhausted\nSpeed.#1.........: {value} kH/s\nProgress.........: {value}/10\n\n".encode())
            return process
        self.factory = output
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        restarted = CrackService()
        restarted.configure_state(manager)
        self.assertEqual([t.progress.current for t in restarted.snapshot.targets], [3, 7])
        self.assertEqual([t.progress.speed for t in restarted.snapshot.targets], ["3.0 kH/s", "7.0 kH/s"])
        self.assertTrue(all(t.elapsed_seconds > 0 for t in restarted.snapshot.targets))
        self.assertTrue(all(t.progress.job_text for t in restarted.snapshot.targets))
        before = restarted.snapshot.targets[0].progress
        restarted.reset_targets((restarted.snapshot.targets[0].target_id,))
        self.assertEqual(restarted.snapshot.targets[0].progress, before)
        restarted._on_target_started(restarted.snapshot.targets[0].hash_file)
        self.assertEqual(restarted.snapshot.targets[0].progress.current, 0)
        self.assertEqual(restarted.snapshot.targets[1].progress.current, 7)
        restarted.deleteLater()

    def test_state_write_failure_blocks_power_and_preserves_previous_file(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        self.service.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        store = self.service._state_store
        previous = store.path.read_bytes()
        with patch.object(store, "save", side_effect=OSError("synthetic state disk full")) as save:
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            self.assertEqual(save.call_count, 1)
        self.assertEqual(store.path.read_bytes(), previous)
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertIn("synthetic state disk full", self.service.snapshot.last_error)
        self.service._run_after_action.assert_not_called()

    def test_state_failure_start_rechecks_once_and_recovers_after_repair(self):
        import ctypes
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        self.service.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        store = self.service._state_store
        previous = store.path.read_bytes()
        error = ctypes.WinError(5) if os.name == "nt" else PermissionError("access denied")
        messages = []
        self.service.messageGenerated.connect(lambda text, level: messages.append((text, level)))
        original_replace = Path.replace
        def replace_state(path, destination):
            if destination == store.path:
                raise error
            return original_replace(path, destination)
        with patch.object(Path, "replace", autospec=True, side_effect=replace_state) as replace_file:
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            self.assertIn("stopping", self.states)
            self.assertEqual(sum(call.args[1] == store.path for call in replace_file.call_args_list), 1)
            self.assertEqual(self.service.snapshot.task_state, "failed")
            self.assertEqual(store.path.read_bytes(), previous)
            self.assertFalse(self.service.start_async(self.options))
            self.assertEqual(sum(call.args[1] == store.path for call in replace_file.call_args_list), 2)
            self.assertTrue(self.service._state_error)
        self.service._run_after_action.assert_not_called()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service._state_error, "")
        self.assertEqual(self.service.snapshot.last_error, "")
        self.assertEqual(self.service.snapshot.task_state, "idle")
        self.assertEqual(store.load()[0]["status"], "exhausted")
        self.assertEqual(sum("保存目标状态失败" in text for text, _ in messages), 2)

    def test_progress_updates_memory_without_fsync_until_target_finishes(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        self.service.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        store = self.service._state_store
        self.service._on_target_started(self.service.snapshot.targets[0].hash_file)
        self.service.snapshot = replace(self.service.snapshot, task_state="running")
        with patch.object(store, "save", wraps=store.save) as save:
            for current in range(1, 20):
                self.service._on_progress({"current": current, "total": 20, "guess": "fixture-secret"})
            save.assert_not_called()
            self.service._on_target_done({"index": 0})
            save.assert_called_once()
        self.assertEqual(store.load()[0]["progress"]["current"], 19)
        self.assertNotIn("fixture-secret", store.path.read_text(encoding="utf-8"))
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")

    def test_result_survives_terminal_state_failure_and_recovery(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        self.service.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        self.options["output_dir"] = str(self.root / "results")
        self.query.return_value = subprocess.CompletedProcess([], 0, b" fixture-password ".hex().encode())
        store = self.service._state_store
        real_save = store.save
        notices, messages = [], []
        self.service.passwordFound.connect(lambda *args: notices.append(args))
        self.service.messageGenerated.connect(lambda text, level: messages.append(text))

        def save(targets, groups=None, root_order=None):
            if targets[0]["status"] == "cracked":
                raise PermissionError("synthetic terminal replace failure")
            real_save(targets, groups, root_order)

        with patch.object(store, "save", side_effect=save):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        target = self.service.snapshot.targets[0]
        self.assertEqual(self.service.password_for_display(target), " fixture-password ")
        self.assertTrue(Path(target.result_file).is_file())
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertEqual(notices, [])
        self.service._run_after_action.assert_not_called()
        # 已完成目标不重算，但显式开始仍先补存内存中的结果引用。
        self.assertFalse(self.service.start_async(self.options))
        self.assertEqual(self.service._state_error, "")
        self.assertEqual(store.load()[0]["status"], "cracked")
        self.assertEqual(store.load()[0]["final_password"], " fixture-password ")
        self.assertNotIn("fixture-password", "\n".join(messages))

    def test_live_cache_progress_without_newline_exceeds_startup_duration(self):
        import time
        class CacheOutput:
            closed = False
            def __init__(self):
                self.index = 0
            def read1(self, size):
                self.index += 1
                if self.index <= 6:
                    time.sleep(0.03)
                    return f"Dictionary cache building fixture.txt: {self.index * 100} bytes ({self.index}.00%)".encode()
                if self.index == 7:
                    return b"\nStatus...........: Exhausted\nProgress.........: 1/1\n"
                return b""
            def close(self):
                self.closed = True
        def output():
            process = FakeProcess()
            process.stdout = CacheOutput()
            return process
        self.factory = output
        with patch.object(HashcatRunner, "STARTUP_TIMEOUT", 0.12):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")

    def test_cache_preparation_cancel_and_stall_have_distinct_outcomes(self):
        class CacheThenSilent(FakeOutput):
            def __init__(self, ended):
                super().__init__(ended)
                self.first = True
            def read1(self, size):
                if self.first:
                    self.first = False
                    return b"Dictionary cache building fixture.txt: 100 bytes (1.00%)"
                return super().read1(size)
        def output():
            process = FakeProcess(hold=True)
            process.stdout = CacheThenSilent(process.ended)
            return process
        self.factory = output
        with patch.object(HashcatRunner, "STARTUP_TIMEOUT", 0.1):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertIn("字典缓存准备", self.service.snapshot.last_error)
        self.assertIn("无法仅凭无输出判断驱动故障", self.service.snapshot.last_error)
        self.service.reset_targets((self.service.snapshot.targets[0].target_id,))
        def stop(snapshot):
            if "字典缓存准备" in snapshot.progress.title and snapshot.task_state != "stopping":
                self.service.stop_async()
        self.service.snapshotChanged.connect(stop)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "pending")
        self.assertTrue(all(p.killed for p in self.processes))


class CrackQueueDialogTests(CrackQueueFixture):
    """真实队列接非模态结果入口，核验通知次数与保存边界。"""

    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QWidget
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from modules.main_pages.packet_capture.crack.result_dialog import CrackResultDialog
        from modules.common_widgets.common_dialogs import MessageDialog

        self.page = QWidget()
        self.page.crack_service = self.service
        self.addCleanup(self.page.deleteLater)
        self.modals = []
        self.slot_errors = []
        patch("sys.excepthook", side_effect=lambda *error: self.slot_errors.append(error)).start()
        self.options.update(output_dir=str(self.root / "results"), auto_open_dir=False)
        self.query.return_value = subprocess.CompletedProcess([], 0, b" fixture-password ".hex().encode())
        self.service.passwordFound.connect(
            lambda *args: PacketCapturePage._show_crack_password(self.page, *args))
        self.service.taskFinishedNotice.connect(
            lambda *args: PacketCapturePage._show_crack_result_notice(self.page, *args))

        def show_summary(dialog):
            self.modals.append("summary")
            QWidget.show(dialog)

        patch.object(MessageDialog, "show", new=show_summary).start()

        def show(dialog):
            self.modals.append("password")
            self.assertEqual(dialog.password_edit.text(), " fixture-password ")
            dialog._copy_password()
            self.assertEqual(self.app.clipboard().text(), " fixture-password ")
            self.assertTrue(Path(self.service.snapshot.targets[self.service.snapshot.current_index].result_file).is_file())
            QWidget.show(dialog)
            self.assertFalse(dialog.isModal())
            # 即使用户尚未关闭结果窗，服务也必须正常收尾。
            self.app.processEvents()

        patch.object(CrackResultDialog, "show", new=show).start()
        patch.object(CrackResultDialog, "exec", side_effect=AssertionError("modal result")).start()
        self.addCleanup(self.app.clipboard().clear)

    def tearDown(self):
        super().tearDown()
        self.assertEqual(self.slot_errors, [])

    def test_single_success_only_password_modal_and_next_run_failure_summary(self):
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.modals, ["password"])
        self.assertFalse(self.service._found_passwords)
        self.service._run_after_action.assert_called_once()
        self.service.reset_targets((self.service.snapshot.targets[0].target_id,))
        self.query.return_value = subprocess.CompletedProcess([], 0, b"")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.modals, ["password", "summary"])

    def test_single_selected_among_history_and_unselected_targets(self):
        self.two_targets()
        first, second = self.service.snapshot.targets
        self.service.snapshot = replace(self.service.snapshot, found_count=8, targets=(
            first, replace(second, selected=False), replace(second, target_id="history", hash_file="history", status="cracked")))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.modals, ["password"])

    def test_multiple_success_keeps_summary(self):
        self.two_targets()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.modals, ["password", "password", "summary"])

    def test_single_exhausted_keeps_summary(self):
        self.query.return_value = subprocess.CompletedProcess([], 0, b"")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.modals, ["summary"])

    def test_single_failure_keeps_summary(self):
        self.popen.side_effect = OSError("synthetic launch failure")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.modals, ["summary"])

    def test_result_write_failure_keeps_summary(self):
        with patch.object(self.service, "_write_password_file", side_effect=OSError("synthetic disk full")):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(self.modals, ["summary"])
        self.service._run_after_action.assert_not_called()

    def test_cancelled_late_success_has_no_modals(self):
        self.service.snapshotChanged.connect(
            lambda snapshot: self.service.stop_async()
            if snapshot.task_state != "stopping" and snapshot.targets[0].status == "cracked" else None)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.modals, [])
        self.assertTrue(Path(self.service.snapshot.targets[0].result_file).is_file())
        self.service._run_after_action.assert_not_called()

    def test_error_after_password_keeps_summary(self):
        done = self.service._on_queue_done
        def late_error(payload):
            done(dict(payload, failed=1, error="synthetic late failure"))
        with patch.object(self.service, "_on_queue_done", side_effect=late_error):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(self.modals, ["password", "summary"])
        self.service._run_after_action.assert_not_called()


if __name__ == "__main__":
    unittest.main()
