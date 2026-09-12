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
        with patch("modules.capture_services.openwrt.workspace.time.monotonic", side_effect=[0, 0, 121]), self.assertRaises(RuntimeError):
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


if __name__ == "__main__":
    unittest.main()
