"""长脚本传输回归；使用本机 shell 与模拟通道，不连接路由器。"""

import subprocess
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from modules.capture_services.openwrt.command_runner import OpenWrtCommandRunner, _command_request
from modules.capture_services.openwrt.signal_commands import signal_command


class LongCommandTests(unittest.TestCase):
    def test_short_commands_unchanged_and_byte_boundary(self):
        self.assertEqual(_command_request('true'), ('true', None))
        self.assertIsNone(_command_request('a' * 8192)[1])
        self.assertIsNotNone(_command_request('a' * 8193)[1])
        self.assertIsNotNone(_command_request('\u4e2d' * 3000)[1])

    def test_all_takeover_requests_fit_exec_limit(self):
        for action in ('takeover_prepare', 'takeover_disable', 'takeover_restore'):
            command = signal_command(action, token='a' * 32, radio='radio0')
            request, data = _command_request(command)
            self.assertLess(len(request.encode()), 9000)
            self.assertTrue(data.startswith(command.encode()))

    def test_shell_complete_and_truncated_input(self):
        shell = Path(r'C:\Program Files\Git\usr\bin\bash.exe')
        if not shell.exists():
            self.skipTest('local shell unavailable')
        command = "printf '%s' 'exact $value';\n#" + 'x' * 10000 + '\n'
        request, data = _command_request(command)
        env = dict(os.environ, PATH=str(shell.parent) + os.pathsep + os.environ.get('PATH', ''))
        result = subprocess.run([str(shell), '-c', request], input=data, capture_output=True, timeout=5, env=env)
        self.assertEqual((result.returncode, result.stdout), (0, b'exact $value'))
        for partial in (data[:100], data[:-1], b''):
            result = subprocess.run([str(shell), '-c', request], input=partial, capture_output=True, timeout=5, env=env)
            self.assertEqual((result.returncode, result.stdout), (125, b''))

    def make_runner(self, event=None, closed=False):
        channel = Mock()
        channel.exit_status_ready.side_effect = lambda: channel.shutdown_write.called
        channel.send_ready.return_value = True
        channel.recv_ready.return_value = False
        channel.recv_stderr_ready.return_value = False
        channel.recv_exit_status.return_value = 0
        accepted = bytearray()
        def send(data):
            if closed:
                return 0
            accepted.extend(data[:300])
            if event is not None:
                event.set()
            return min(300, len(data))
        channel.send.side_effect = send
        client = Mock(connected=True)
        client.exec_command.return_value = (object(), object(), object(), channel)
        return OpenWrtCommandRunner(client), channel, accepted

    def test_partial_sends_finish_once_and_release_channel(self):
        runner, channel, accepted = self.make_runner()
        with patch('modules.capture_services.openwrt.command_runner.time.sleep'):
            result = runner.run('fixture', '#' + 'x' * 10000, 2)
        self.assertEqual(result.exit_code, 0)
        self.assertGreater(len(accepted), 10000)
        channel.shutdown_write.assert_called_once()
        channel.close.assert_called()
        self.assertLess(len(runner.ssh_client.exec_command.call_args.args[0]), 9000)

    def test_cancel_mid_input_never_sends_completion(self):
        event = threading.Event()
        runner, channel, accepted = self.make_runner(event)
        with patch('modules.capture_services.openwrt.command_runner.time.sleep'):
            result = runner.run('fixture', '#' + 'x' * 10000, 2, event)
        self.assertTrue(result.cancelled)
        self.assertEqual(len(accepted), 300)
        channel.shutdown_write.assert_not_called()
        channel.close.assert_called()

    def test_closed_input_is_not_success(self):
        runner, channel, accepted = self.make_runner(closed=True)
        with self.assertRaises(EOFError):
            runner.run('fixture', '#' + 'x' * 10000, 2)
        channel.close.assert_called()


if __name__ == '__main__':
    unittest.main()
