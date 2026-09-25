"""Offline coverage for first-failure propagation and safe diagnostics."""

import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.capture_services.openwrt.command_runner import (
    CommandExecutionTimeout, RemoteCommandResult, require_command_completion,
)
from modules.capture_services.openwrt.remote_process import RemoteProcessManager, RemoteProcessHandle

from modules.capture_services.capture_logging import save_ssh_failure
from modules.capture_services.openwrt.handshake_capture import OpenWrtHandshakeCapture
from modules.capture_services.openwrt.models import CaptureCleanupError
from modules.capture_services.openwrt.workspace import CaptureWorkspaceManager


class TransportFailureTests(unittest.TestCase):
    def test_execution_timeout_stops_remaining_clients_and_saves_first_action(self):
        runner = Mock()
        runner.run.return_value = RemoteCommandResult(
            "deauth_client", -1, stderr="SECRET", timed_out=True, elapsed_seconds=15.2,
        )
        capture = OpenWrtHandshakeCapture(runner, Mock())
        with patch("modules.capture_services.openwrt.handshake_capture.time.sleep") as sleep:
            with self.assertRaises(CommandExecutionTimeout) as caught:
                capture._deauth_clients("ap", ("client1", "client2"), "monitor", None)
        runner.run.assert_called_once()
        sleep.assert_not_called()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(save_ssh_failure(folder, caught.exception, True))
            text = path.read_text(encoding="utf-8")
            failure = json.loads(text)["failures"][0]
        self.assertEqual(failure["stage"], "execute")
        self.assertEqual(failure["action"], "deauth_client")
        self.assertEqual(failure["elapsed_seconds"], 15.2)
        self.assertNotIn("SECRET", text)

    def test_nonzero_exit_still_allows_next_client(self):
        runner = Mock()
        runner.run.side_effect = [RemoteCommandResult("deauth_client", 1),
                                  RemoteCommandResult("deauth_client", 0)]
        with patch("modules.capture_services.openwrt.handshake_capture.time.sleep"):
            result = OpenWrtHandshakeCapture(runner, Mock())._deauth_clients(
                "ap", ("client1", "client2"), "monitor", None)
        self.assertEqual(result, 1)
        self.assertEqual(runner.run.call_count, 2)

    def test_poll_timeout_is_not_process_exit(self):
        runner = Mock()
        runner.run.return_value = RemoteCommandResult("poll_fixture", -1, timed_out=True)
        manager = RemoteProcessManager(runner)
        handle = RemoteProcessHandle(123, "456", "fixture", "task", "/fixture")
        manager.register(handle)
        with self.assertRaises(CommandExecutionTimeout):
            manager.is_running(handle)
        self.assertEqual(manager.handles(), (handle,))

    def test_cancel_takes_precedence_over_timeout(self):
        with self.assertRaises(InterruptedError):
            require_command_completion(RemoteCommandResult("fixture", -1, timed_out=True, cancelled=True))

    def test_live_refresh_propagates_transport_failure_and_cancel(self):
        capture = OpenWrtHandshakeCapture(Mock(), Mock())
        manager = Mock()
        error = TimeoutError("first failure")
        manager.download_atomic.side_effect = error
        event = Event()
        workspace = SimpleNamespace(local_dir=Path("unused"))
        with self.assertRaises(TimeoutError) as caught:
            capture._refresh_live_clients(workspace, manager, "remote", "", "ap", event)
        self.assertIs(caught.exception, error)
        self.assertIs(manager.download_atomic.call_args.args[-1], event)
        manager.download_atomic.side_effect = FileNotFoundError()
        self.assertEqual(capture._refresh_live_clients(workspace, manager, "remote", "", "ap", event), ())
        event.set()
        manager.reset_mock()
        with self.assertRaises(InterruptedError):
            capture._refresh_live_clients(workspace, manager, "remote", "", "ap", event)
        manager.download_atomic.assert_not_called()

    def test_command_transport_failure_stops_remaining_clients(self):
        runner = Mock()
        runner.run.side_effect = TimeoutError("first failure")
        capture = OpenWrtHandshakeCapture(runner, Mock())
        with self.assertRaises(TimeoutError):
            capture._deauth_clients("ap", ("client1", "client2"), "monitor", None)
        runner.run.assert_called_once()

    def test_download_timeout_discards_transfer_not_login(self):
        ssh = Mock(connected=True)
        ssh.transfer.return_value = nullcontext()
        sftp = ssh.open_sftp.return_value
        sftp.get.side_effect = TimeoutError("first failure")
        manager = CaptureWorkspaceManager(ssh, Mock())
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(RuntimeError) as caught:
                manager.download_atomic("remote", Path(folder) / "result")
        self.assertIs(caught.exception.__cause__, sftp.get.side_effect)
        self.assertEqual(caught.exception.__cause__.ssh_stage, "download")
        ssh.open_sftp.assert_called_once()
        ssh.drop_sftp.assert_called_once()
        ssh.close.assert_not_called()

    def test_dead_connection_does_not_retry(self):
        ssh = Mock(connected=False)
        ssh.transfer.return_value = nullcontext()
        ssh.open_sftp.side_effect = RuntimeError("first failure")
        manager = CaptureWorkspaceManager(ssh, Mock())
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(RuntimeError) as caught:
                manager.download_atomic("remote", Path(folder) / "result")
        self.assertIs(caught.exception.__cause__, ssh.open_sftp.side_effect)
        ssh.open_sftp.assert_called_once()

    def test_diagnostic_keeps_primary_metadata_without_sensitive_text(self):
        original = TimeoutError("SECRET command and credentials")
        original.ssh_stage = "sftp_negotiation"
        original.ssh_kind = "sftp"
        error = CaptureCleanupError("cleanup failed", ("cleanup",), primary_error=original)
        error.__cause__ = RuntimeError("cleanup SECRET")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(save_ssh_failure(folder, error, True))
            first = path.read_text(encoding="utf-8")
            data = json.loads(first)
            self.assertEqual(data["failures"][0]["stage"], "sftp_negotiation")
            self.assertNotIn("SECRET", first)
            save_ssh_failure(folder, original, False)
            self.assertEqual(path.read_text(encoding="utf-8"), first)


if __name__ == "__main__":
    unittest.main()
