"""Login failure messages use offline SSH substitutes only."""
import unittest
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock, patch
from paramiko import AuthenticationException, BadAuthenticationType
from modules.capture_services.openwrt.ssh_client import OpenWrtSshClient
from modules.capture_services.openwrt.models import OpenWrtSessionSnapshot
from modules.capture_services.capture_service import CaptureService
from modules.capture_services.task_worker import CaptureTaskWorker


class LoginMessageTests(unittest.TestCase):
    def failure(self, error, method="password"):
        ssh = OpenWrtSshClient()
        ssh.configure("router.example", 22, "root")
        client = Mock()
        client.connect.side_effect = error
        with patch("paramiko.SSHClient", return_value=client), self.assertRaises(RuntimeError) as caught:
            ssh.connect(password="mock-password-do-not-log", auth_method=method,
                        private_key_path="mock-key")
        client.close.assert_called_once()
        self.assertFalse(ssh.connected)
        self.assertIsNone(ssh._connecting_client)
        self.assertIs(caught.exception.__cause__, error)
        text = str(caught.exception)
        self.assertNotIn("mock-password-do-not-log", text)
        self.assertNotIn("Authentication", text)
        return text

    def test_password_rejection_says_responded_but_not_logged_in(self):
        text = self.failure(AuthenticationException("Authentication failed."))
        self.assertIn("\u8def\u7531\u5668\u5df2\u56de\u5e94", text)
        self.assertIn("\u672a\u767b\u5f55\u6210\u529f", text)
        self.assertIn("\u7528\u6237\u540d\u6216\u5bc6\u7801", text)

    def test_private_key_rejection_does_not_blame_password(self):
        text = self.failure(AuthenticationException("Authentication failed."), "private_key")
        self.assertIn("\u79c1\u94a5", text)
        self.assertNotIn("\u5bc6\u7801\u8f93\u5165\u9519\u8bef", text)

    def test_disabled_password_login_does_not_blame_password(self):
        text = self.failure(BadAuthenticationType("Bad authentication type", ["publickey"]))
        self.assertIn("\u4e0d\u5141\u8bb8\u4f7f\u7528\u5f53\u524d\u65b9\u5f0f", text)
        self.assertNotIn("\u5bc6\u7801\u8f93\u5165\u9519\u8bef", text)

    def test_auth_timeout_is_not_rejection(self):
        text = self.failure(AuthenticationException("Authentication timeout."))
        self.assertIn("\u767b\u5f55\u670d\u52a1\u5df2\u8fde\u901a", text)
        self.assertIn("\u8d85\u65f6", text)
        self.assertNotIn("\u62d2\u7edd", text)

    def test_disconnect_during_auth_does_not_claim_password_error(self):
        text = self.failure(AuthenticationException("Authentication failed: transport shut down or saw EOF"))
        self.assertIn("\u65e0\u6cd5\u786e\u5b9a", text)
        self.assertNotIn("\u8def\u7531\u5668\u5df2\u56de\u5e94", text)

    def test_connect_timeout_does_not_claim_router_was_reached(self):
        text = self.failure(TimeoutError("timed out"))
        self.assertIn("\u8d85\u65f6", text)
        self.assertNotIn("\u5df2\u56de\u5e94", text)
        self.assertNotIn("\u5df2\u8fde\u901a", text)

    def test_unknown_exception_remains_unchanged(self):
        ssh = OpenWrtSshClient()
        error = ValueError("unchanged diagnostic")
        client = Mock()
        client.connect.side_effect = error
        with patch("paramiko.SSHClient", return_value=client), self.assertRaises(ValueError) as caught:
            ssh.connect(password="mock-password")
        self.assertIs(caught.exception, error)
        client.close.assert_called_once()

    def test_worker_and_service_keep_plain_message_and_failed_state(self):
        message = "\u8def\u7531\u5668\u5df2\u56de\u5e94\uff0c\u4f46\u672a\u767b\u5f55\u6210\u529f\u3002"
        worker = CaptureTaskWorker(Mock(side_effect=RuntimeError(message)), Event())
        errors = []
        worker.failed.connect(lambda summary, detail: errors.append((summary, detail)))
        worker.run()
        service = SimpleNamespace(
            openwrt_backend=SimpleNamespace(snapshot=OpenWrtSessionSnapshot(), disconnect=Mock()),
            _openwrt_password="mock-password", openwrtSnapshotChanged=Mock(),
            settingsMessageGenerated=Mock(), task_controller=Mock())
        CaptureService._on_openwrt_worker_failed(service, *errors[0])
        service.openwrt_backend.disconnect.assert_called_once()
        self.assertEqual(service._openwrt_password, "")
        self.assertEqual(service.openwrt_backend.snapshot.connection_state.value, "failed")
        self.assertEqual(service.openwrt_backend.snapshot.connection_detail, message)
        displayed = service.settingsMessageGenerated.emit.call_args.args[0]
        self.assertIn(message, displayed)
        self.assertNotIn("\u8ba4\u8bc1\u4fe1\u606f", displayed)
        service.task_controller.finish.assert_called_once_with(failed=True)


if __name__ == "__main__":
    unittest.main()
