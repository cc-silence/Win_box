"""自动任务所依赖的停止、严格恢复和下载期限边界，全部离线模拟。"""

import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.capture_services.openwrt.handshake_capture import OpenWrtHandshakeCapture
from modules.capture_services.openwrt.models import CaptureCleanupError
from modules.capture_services.openwrt.radio_policy import IdleRadioUnavailable
from modules.capture_services.openwrt.wifi_scanner import OpenWrtWifiScanner
from modules.capture_services.openwrt.workspace import CaptureWorkspaceManager
from modules.capture_services.test_auto_handshake import point


class CleanupDeadTransportTests(unittest.TestCase):
    """SSH 已死时清理直接推迟，不逐条吃满超时再报错。"""

    def _backend(self, connected):
        from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=connected)
        backend.radio_session = Mock()
        backend.radio_session.active = False
        return backend

    def test_restore_skips_remote_when_disconnected(self):
        backend = self._backend(False)
        errors = backend._restore_task_wireless(Mock(), None)
        self.assertEqual(errors, [])
        backend.radio_session.restore.assert_not_called()

    def test_restore_defers_with_note_when_dead_and_pending(self):
        backend = self._backend(False)
        backend.radio_session.active = True
        errors = backend._restore_task_wireless(Mock(), Mock())
        self.assertEqual(len(errors), 1)
        self.assertIn("下次连接", errors[0])
        backend.radio_session.restore.assert_not_called()

    def test_restore_runs_when_connected(self):
        backend = self._backend(True)
        errors = backend._restore_task_wireless(Mock(), None)
        backend.radio_session.restore.assert_called_once()
        self.assertEqual(errors, [])

    def test_loss_during_interface_cleanup_skips_takeover_and_refresh(self):
        backend = self._backend(True)
        backend.radio_session.active = True
        backend.radio_takeover = Mock()
        backend._notify_signal_changed = Mock()

        def fail_restore(**kwargs):
            backend.ssh_client.connected = False
            raise TimeoutError("channel timeout")

        backend.radio_session.restore.side_effect = fail_restore
        errors = backend._restore_task_wireless(Mock(), Mock())
        self.assertEqual(len(errors), 2)
        self.assertIn("channel timeout", errors[0])
        backend.radio_takeover.restore.assert_not_called()
        backend._notify_signal_changed.assert_not_called()

    def test_dead_transport_keeps_owned_process_and_interface(self):
        from modules.capture_services.openwrt.ssh_client import OpenWrtSshClient
        from modules.capture_services.openwrt.command_runner import OpenWrtCommandRunner
        from modules.capture_services.openwrt.remote_process import RemoteProcessManager, RemoteProcessHandle
        ssh = OpenWrtSshClient()
        manager = RemoteProcessManager(OpenWrtCommandRunner(ssh))
        handle = RemoteProcessHandle(123, "456", "fixture", "owned", "/tmp/owned")
        manager.register(handle)
        with self.assertLogs("winbox.capture", level="WARNING"), self.assertRaises(RuntimeError):
            manager.stop(handle)
        self.assertEqual(manager.handles(), (handle,))
        backend = self._backend(False)
        backend.radio_session.active = True
        backend.process_manager = manager
        backend.workspace_manager = Mock()
        record = backend.radio_session.record
        with patch("modules.capture_services.local_cache_cleanup.acknowledge_session") as acknowledge:
            with self.assertRaises(CaptureCleanupError):
                backend._finish_capture_task(Mock())
        self.assertFalse(acknowledge.call_args.args[1])
        self.assertIs(backend.radio_session.record, record)
        backend.workspace_manager.cleanup_remote.assert_not_called()
        self.assertEqual(manager.handles(), (handle,))

    def test_takeover_announces_signal_sync(self):
        from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
        backend = OpenWrtCaptureBackend()
        record = SimpleNamespace(radio="radio0")
        backend._takeover_phy_for_session = Mock(return_value=record)
        messages = []
        with patch(
            "modules.capture_services.backends.openwrt_backend.read_iwdev_complete",
            return_value=({"phy0": ["wlan0"]}, {"phy0": 1}, {"expected": ["phy0"]}),
        ):
            result = backend._maybe_takeover(
                Mock(), "session", "phy0",
                {"idle_radio_only": False, "allow_radio_takeover": True},
                Event(), "tag", target_channel=6,
                message_callback=lambda text, level: messages.append((text, level)),
            )
        self.assertIs(result, record)
        self.assertTrue(any("信号管理页" in text for text, _level in messages))


class CaptureCleanupTests(unittest.TestCase):
    def test_handshake_stop_failure_keeps_primary_error(self):
        process = Mock()
        process.stop.side_effect = RuntimeError("owned process not stopped")
        capture = OpenWrtHandshakeCapture(Mock(), process)
        capture._verify_tuned_channel = Mock(side_effect=RuntimeError("primary failure"))
        workspace = SimpleNamespace(remote_dir="/tmp/mock", local_dir=Path("mock"))
        with self.assertRaises(CaptureCleanupError) as caught:
            capture.capture_passive(workspace, "mock", "s", point(), 5, Mock(), Event())
        self.assertIn("primary failure", str(caught.exception))
        self.assertIn("owned process not stopped", caught.exception.cleanup_errors[0])
        process.stop.assert_called_once_with(process.start.return_value)

    def test_scan_stop_failure_keeps_primary_error(self):
        process = Mock()
        process.is_running.return_value = False
        process.stop.side_effect = RuntimeError("owned process not stopped")
        scan = OpenWrtWifiScanner(Mock(), process)
        workspace = SimpleNamespace(remote_dir="/tmp/mock", local_dir=Path("mock"))
        with patch("modules.capture_services.openwrt.wifi_scanner.read_monitor_status", return_value="ready"), patch(
            "modules.capture_services.openwrt.wifi_scanner.monitor_lost_note", return_value="fixture-primary",
        ), self.assertRaises(CaptureCleanupError) as caught:
            scan.scan(workspace, "mock", "s", "2.4G", 5, 1, Mock(), Event())
        self.assertIn("fixture-primary", str(caught.exception))
        self.assertIn("owned process not stopped", caught.exception.cleanup_errors[0])

    def test_strict_idle_healing_rejection_is_not_swallowed(self):
        runner, process = Mock(), Mock()
        runner.run.return_value = SimpleNamespace(exit_code=1)
        process.is_running.return_value = True
        heal = Mock(side_effect=IdleRadioUnavailable("busy now"))
        capture = OpenWrtHandshakeCapture(runner, process)
        with self.assertRaises(IdleRadioUnavailable):
            capture._verify_tuned_channel(Mock(), "mock", 6, Event(), heal)
        heal.assert_called_once()


class TransferDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "result.cap"
        self.path.write_bytes(b"previous verified bytes")
        self.ssh = Mock()
        self.ssh.transfer.side_effect = lambda event: nullcontext()
        self.sftp = self.ssh.open_sftp.return_value
        self.manager = CaptureWorkspaceManager(self.ssh, Mock())
        self.event = Event()
        p = patch("modules.capture_services.openwrt.workspace._TRANSFER_ATTEMPTS", 1)
        p.start()
        self.addCleanup(p.stop)

    def test_success_is_atomic_and_has_cancel_callback_and_channel_timeout(self):
        def transfer(remote, local, callback, prefetch):
            self.assertFalse(prefetch)
            Path(local).write_bytes(b"new fixture bytes")
            callback(17, 17)
        self.sftp.get.side_effect = transfer
        self.manager.download_atomic("/tmp/mock", self.path, self.event)
        self.assertEqual(self.path.read_bytes(), b"new fixture bytes")
        self.sftp.get_channel.return_value.settimeout.assert_called_once_with(10)
        self.ssh.open_sftp.assert_called_once_with(timeout=10, cancel_event=self.event)

    def test_cancel_mid_transfer_preserves_old_file_and_removes_partial(self):
        def transfer(remote, local, callback, prefetch):
            Path(local).write_bytes(b"partial")
            self.event.set()
            callback(7, 99)
        self.sftp.get.side_effect = transfer
        with self.assertRaises(RuntimeError):
            self.manager.download_atomic("/tmp/mock", self.path, self.event)
        self.assertEqual(self.path.read_bytes(), b"previous verified bytes")
        self.assertFalse(self.path.with_suffix(".cap.part").exists())
        self.sftp.get.assert_called_once()

    def test_cancel_before_transfer_never_opens_connection(self):
        self.event.set()
        with self.assertRaises(RuntimeError):
            self.manager.download_atomic("/tmp/mock", self.path, self.event)
        self.ssh.open_sftp.assert_not_called()

    def test_transfer_deadline_is_enforced_without_waiting(self):
        def transfer(remote, local, callback, prefetch):
            callback(1, 99)
        self.sftp.get.side_effect = transfer
        with patch("modules.capture_services.openwrt.workspace.time.monotonic", side_effect=[0, 0, 0, 121, 121]), self.assertRaises(RuntimeError):
            self.manager.download_atomic("/tmp/mock", self.path, self.event)
        self.assertEqual(self.path.read_bytes(), b"previous verified bytes")

    def test_upload_is_atomic_and_bounded(self):
        self.manager.upload_atomic(self.path, "/tmp/mock/capture.bpf", self.event)
        self.sftp.get_channel.return_value.settimeout.assert_called_once_with(10)
        self.assertTrue(callable(self.sftp.put.call_args.kwargs["callback"]))
        self.sftp.rename.assert_called_once_with("/tmp/mock/capture.bpf.part", "/tmp/mock/capture.bpf")

    def test_upload_cancel_and_deadline_never_publish_partial_file(self):
        for cancelled in (True, False):
            with self.subTest(cancelled=cancelled):
                self.event.clear()
                self.sftp.reset_mock()

                def transfer(local, remote, callback):
                    if cancelled:
                        self.event.set()
                    callback(1, 99)

                self.sftp.put.side_effect = transfer
                with patch("modules.capture_services.openwrt.workspace.time.monotonic", side_effect=[0, 0, 121]), self.assertRaises(RuntimeError):
                    self.manager.upload_atomic(self.path, "/tmp/mock/capture.bpf", self.event)
                self.sftp.rename.assert_not_called()
                self.sftp.remove.assert_called_once_with("/tmp/mock/capture.bpf.part")
                self.sftp.put.assert_called_once()


class LogTailPortabilityTests(unittest.TestCase):
    """精简固件可能没有 tail：读日志命令必须自带 dd/cat 兜底。"""

    def test_tail_command_falls_back_without_tail(self):
        from modules.capture_services.openwrt.remote_process import _log_tail_command
        command = _log_tail_command("/tmp/owned/hcxdumptool.log", 20)
        self.assertIn("tail -n 20", command)
        self.assertIn("||", command)
        self.assertIn("dd", command)
        self.assertIn("cat", command)
        self.assertIn("/tmp/owned/hcxdumptool.log", command)

    def test_read_returns_last_lines_and_truncates_python_side(self):
        from modules.capture_services.openwrt.command_runner import RemoteCommandResult
        from modules.capture_services.openwrt.remote_process import RemoteProcessManager, RemoteProcessHandle
        runner = Mock()
        body = "\n".join(f"line{i}" for i in range(1, 51))
        runner.run.return_value = RemoteCommandResult("read_hcxdumptool_log", 0, body)
        manager = RemoteProcessManager(runner)
        handle = RemoteProcessHandle(1, "2", "hcxdumptool", "s", "/tmp/owned", "/tmp/owned/hcxdumptool.log")
        tail = manager.read_log_tail(handle, 20)
        lines = tail.splitlines()
        self.assertEqual(len(lines), 20)
        self.assertEqual(lines[0], "line31")
        self.assertEqual(lines[-1], "line50")

    def test_session_diag_note_points_at_existing_diag(self):
        from modules.capture_services.backends.openwrt_backend import _session_diag_note
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(_session_diag_note(SimpleNamespace(local_dir=Path(d))), "")
            target = Path(d) / "hcxdumptool-wireless-diag.txt"
            target.write_text("fixture", encoding="utf-8")
            note = _session_diag_note(SimpleNamespace(local_dir=Path(d)))
            self.assertIn("现场诊断已保存", note)
            self.assertIn("hcxdumptool-wireless-diag.txt", note)


if __name__ == "__main__":
    unittest.main()
