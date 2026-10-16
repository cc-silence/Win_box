"""连接失效和资源移交回归；只使用离线替身。"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

from paramiko.ssh_exception import ChannelException, SSHException
from modules.capture_services.openwrt.ssh_client import OpenWrtSshClient
from modules.capture_services.openwrt.command_runner import OpenWrtCommandRunner


class SshLifecycleTests(unittest.TestCase):
    """验证真实等待线程的取消、超时和迟到回收。"""

    def setUp(self):
        self.ssh = OpenWrtSshClient()
        self.client = Mock()
        self.client.get_transport.return_value.is_active.return_value = True
        self.ssh._client = self.client
        self.streams = (Mock(), Mock(), Mock())
        self.channel = self.streams[1].channel
        self.transport = self.client.get_transport.return_value
        self.transport.open_session.return_value = self.channel
        self.channel.makefile_stdin.return_value = self.streams[0]
        self.channel.makefile.return_value = self.streams[1]
        self.channel.makefile_stderr.return_value = self.streams[2]

    def test_paramiko_timeout_invalidates_active_transport(self):
        self.transport.open_session.side_effect = SSHException("Timeout opening channel.")
        with self.assertRaises(SSHException):
            self.ssh.exec_command("private command", 1)
        self.assertFalse(self.ssh.connected)
        self.client.close.assert_called_once()
        with self.assertRaises(RuntimeError):
            self.ssh.exec_command("cleanup", 1)
        self.transport.open_session.assert_called_once()

    def test_cancel_wins_when_open_operation_fails_at_same_time(self):
        event = Event()
        def opening(**kwargs):
            event.set()
            raise SSHException("Channel closed.")
        self.transport.open_session.side_effect = opening
        with self.assertRaises(InterruptedError):
            self.ssh.exec_command("command", 1, event)
        self.assertTrue(self.ssh.connected)
        self.client.close.assert_not_called()

    def test_explicit_channel_rejection_keeps_connection(self):
        self.transport.open_session.side_effect = ChannelException(1, "rejected")
        with self.assertRaises(ChannelException):
            self.ssh.exec_command("command", 1)
        self.assertTrue(self.ssh.connected)
        self.client.close.assert_not_called()

    def delayed_open(self, kind, action):
        entered, release, disposed = Event(), Event(), Event()
        event = Event()
        resource = self.channel
        close = resource.close
        close.side_effect = disposed.set

        def opening(*args, **kwargs):
            entered.set()
            if not release.wait(3):
                raise AssertionError("fixture release missing")
            return resource

        opener = self.transport.open_session
        opener.side_effect = opening
        call = (lambda: self.ssh.open_sftp(0.15 if action == "timeout" else 2, event)) if kind == "sftp" else (
            lambda: self.ssh.exec_command("private command", 0.15 if action == "timeout" else 2, event)
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(call)
            try:
                self.assertTrue(entered.wait(1))
                replacement = None
                if action == "cancel":
                    event.set()
                elif action == "replace":
                    self.ssh.close()
                    replacement = Mock()
                    replacement.get_transport.return_value.is_active.return_value = True
                    self.ssh._client = replacement
                expected = TimeoutError if action == "timeout" else RuntimeError
                with self.assertRaises(expected):
                    future.result(1)
            finally:
                release.set()
            self.assertTrue(disposed.wait(1))
        self.assertIsNone(self.ssh._sftp)
        if action == "timeout":
            self.assertFalse(self.ssh.connected)
            self.client.close.assert_called_once()
        else:
            self.assertTrue(self.ssh.connected)
            if replacement is not None:
                replacement.close.assert_not_called()
            else:
                self.client.close.assert_not_called()

    def test_late_resources_are_closed(self):
        for kind in ("command", "sftp"):
            for action in ("cancel", "timeout", "replace"):
                with self.subTest(kind=kind, action=action):
                    self.setUp()
                    self.delayed_open(kind, action)

    def test_sftp_reuse_and_drop_closes_only_transfer(self):
        with patch("paramiko.SFTPClient") as factory:
            resource = self.ssh.open_sftp()
            self.assertIs(self.ssh.open_sftp(), resource)
            factory.assert_called_once_with(self.channel)
        self.transport.open_session.assert_called_once()
        self.ssh.drop_sftp()
        resource.close.assert_called_once()
        self.assertTrue(self.ssh.connected)

    def test_old_failure_cannot_invalidate_new_client(self):
        old = self.client
        replacement = Mock()
        self.ssh._client = replacement
        self.ssh._invalidate(old)
        self.assertIs(self.ssh._client, replacement)
        replacement.close.assert_not_called()

    def test_open_failure_logs_metadata_without_command(self):
        self.transport.open_session.side_effect = SSHException("Timeout opening channel.")
        with self.assertLogs("winbox.capture", level="WARNING") as logs:
            with self.assertRaises(SSHException):
                OpenWrtCommandRunner(self.ssh).run("poll_owned_process", "SECRET-COMMAND", 1)
        message = " ".join(logs.output)
        for field in ("stage=channel_open", "type=SSHException", "connected_before=True",
                      "connected_after=False", "elapsed=", "poll_owned_process"):
            self.assertIn(field, message)
        self.assertNotIn("SECRET", message)

    def test_post_open_timeouts_keep_login(self):
        for stage in ("exec_request", "sftp_subsystem", "sftp_negotiation"):
            with self.subTest(stage=stage):
                self.setUp()
                if stage == "exec_request":
                    self.channel.exec_command.side_effect = TimeoutError("secret")
                elif stage == "sftp_subsystem":
                    self.channel.invoke_subsystem.side_effect = TimeoutError("secret")
                with patch("paramiko.SFTPClient", side_effect=TimeoutError("secret")):
                    with self.assertRaises(TimeoutError) as caught:
                        if stage == "exec_request":
                            self.ssh.exec_command("secret", 1)
                        else:
                            self.ssh.open_sftp(1)
                self.assertEqual(caught.exception.ssh_stage, stage)
                self.assertTrue(self.ssh.connected)
                self.assertIsNone(self.ssh._sftp)
                self.client.close.assert_not_called()
                self.channel.close.assert_called()
                self.channel.exec_command.side_effect = None
                self.ssh.exec_command("next command", 1)

    def test_first_open_failure_is_retained(self):
        self.transport.open_session.side_effect = SSHException("Timeout opening channel.")
        with self.assertRaises(SSHException):
            self.ssh.exec_command("command", 1)
        with self.assertRaisesRegex(RuntimeError, "Timeout opening channel"):
            self.ssh.exec_command("cleanup", 1)

    def test_execution_timeout_keeps_connection(self):
        channel = self.streams[1].channel
        channel.exit_status_ready.return_value = False
        channel.recv_ready.return_value = False
        channel.recv_stderr_ready.return_value = False
        with self.assertLogs("winbox.capture", level="WARNING") as logs:
            result = OpenWrtCommandRunner(self.ssh).run("long_command", "SECRET", 0.05)
        self.assertTrue(result.timed_out)
        self.assertGreaterEqual(result.elapsed_seconds, 0.05)
        self.assertTrue(self.ssh.connected)
        self.client.close.assert_not_called()
        self.assertIn("stage=execute", " ".join(logs.output))
        channel.close.assert_called()

    def test_cancel_closes_channel_while_exec_or_subsystem_ack_is_pending(self):
        for kind in ("command", "sftp"):
            with self.subTest(kind=kind):
                self.setUp()
                entered, closed, event = Event(), Event(), Event()
                self.channel.close.side_effect = closed.set

                def acknowledge(*args):
                    entered.set()
                    if not closed.wait(2):
                        raise AssertionError("pending channel was not closed")
                    raise SSHException("Channel closed.")

                operation = self.channel.exec_command if kind == "command" else self.channel.invoke_subsystem
                operation.side_effect = acknowledge
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(self.ssh.exec_command, "command", 1, event) if kind == "command" else (
                        pool.submit(self.ssh.open_sftp, 1, event))
                    self.assertTrue(entered.wait(1))
                    event.set()
                    with self.assertRaises(InterruptedError):
                        future.result(1)
                    self.assertTrue(closed.wait(1))
                self.assertTrue(self.ssh.connected)
                self.client.close.assert_not_called()

    def test_late_completed_streams_and_sftp_are_disposed_after_cancel(self):
        for kind in ("command", "sftp"):
            with self.subTest(kind=kind):
                self.setUp()
                entered, release, disposed, event = Event(), Event(), Event(), Event()
                sftp = Mock()
                resource = self.streams[0] if kind == "command" else sftp
                resource.close.side_effect = disposed.set

                def finish_late(*args):
                    entered.set()
                    if not release.wait(2):
                        raise AssertionError("fixture release missing")
                    return sftp

                if kind == "command":
                    self.channel.exec_command.side_effect = finish_late
                with patch("paramiko.SFTPClient", side_effect=finish_late), ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(self.ssh.exec_command, "command", 1, event) if kind == "command" else (
                        pool.submit(self.ssh.open_sftp, 1, event))
                    try:
                        self.assertTrue(entered.wait(1))
                        event.set()
                        with self.assertRaises(InterruptedError):
                            future.result(1)
                    finally:
                        release.set()
                    self.assertTrue(disposed.wait(1))
                self.assertIsNone(self.ssh._sftp)
                self.assertTrue(self.ssh.connected)


if __name__ == "__main__":
    unittest.main()
