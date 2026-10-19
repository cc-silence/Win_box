"""共享更新授权回归：模拟授权与无特权原生管道探针，不安装软件。"""
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import uuid
import _winapi

from modules.platform_services import update_elevation as elevation
from modules.platform_services import firewall_session as session_service
from modules.platform_services.admin_command_worker import AdminCommandJobs
from modules.platform_services.firewall_session import FirewallSession
from modules.platform_services.firewall_session_transport import PIPE_PREFIX
from modules.platform_services.firewall_session_worker import validate_request, serve_connection


class CommandContractTests(unittest.TestCase):
    def request(self):
        return {'operation': 'execute', 'file': sys.executable, 'args': '', 'directory': None,
                'timeout_ms': 10000, 'show_window': False, 'reply_address': PIPE_PREFIX + '0' * 32}

    def test_validate_local_command_and_reject_malformed_inputs(self):
        valid = self.request()
        self.assertIs(validate_request(valid), valid)
        for changes in ({'file': 'relative.exe'}, {'file': '//server/share/app.exe'}, {'file': 'C:/missing.exe'},
                        {'directory': 'relative'}, {'timeout_ms': 0}, {'timeout_ms': True},
                        {'timeout_ms': elevation.MAX_COMMAND_TIMEOUT_MS + 1}, {'args': '\x00'},
                        {'show_window': 1}, {'reply_address': 'remote'}, {'reply_address': None}, {'extra': 'field'}):
            with self.subTest(changes=changes), self.assertRaises((ValueError, FileNotFoundError)):
                validate_request({**valid, **changes})
        self.assertIs(validate_request({**valid, 'timeout_ms': elevation.MAX_COMMAND_TIMEOUT_MS})['timeout_ms'], elevation.MAX_COMMAND_TIMEOUT_MS)

    def test_public_client_preserves_cancel_code_and_never_falls_back(self):
        with patch.object(elevation, 'PipeEndpoint') as factory, patch.object(
            session_service, 'request_firewall', return_value={'success': False, 'code': 1223, 'error': 'cancelled'}
        ) as request, patch('logging.Logger.warning'):
            factory.return_value.address = PIPE_PREFIX + '0' * 32
            self.assertEqual(elevation.run_elevated_update(sys.executable, show_window=False), (False, 1223))
            factory.return_value.accept.assert_not_called()
            factory.return_value.close.assert_called_once()
            request.assert_called_once()

    def test_invalid_executable_never_requests_authorization(self):
        with patch.object(session_service, 'request_firewall') as request, patch('logging.Logger.warning'):
            self.assertEqual(elevation.run_elevated_update('C:/nonexistent-fixture.exe'), (False, 1))
            request.assert_not_called()

    def test_installer_scripts_post_scripts_and_kill_use_same_entry(self):
        from modules.update_services import strategy_executor
        from modules.main_pages import update_worker
        from modules.platform_services import elevated_process_kill
        for module in (strategy_executor, update_worker, elevated_process_kill):
            self.assertIs(module.run_elevated, elevation.run_elevated_update)

    def test_worker_self_test_rejects_commands(self):
        with patch('modules.platform_services.firewall_session_worker.receive_json', side_effect=[self.request(), EOFError()]), patch(
            'modules.platform_services.firewall_session_worker.send_json'
        ) as send, patch('modules.platform_services.admin_command_worker.AdminCommandJobs') as jobs:
            serve_connection(MagicMock(), self_test_only=True, parent_pid=os.getpid())
        self.assertFalse(send.call_args.args[1]['success'])
        jobs.assert_not_called()

    def test_window_and_exit_code_contract_without_running_installer(self):
        jobs = AdminCommandJobs(os.getpid())
        self.addCleanup(jobs.close)
        for visible in (False, True):
            request = {**self.request(), 'show_window': visible}
            process = MagicMock()
            process._handle = 123
            process.wait.return_value = 3010
            process.poll.return_value = 3010
            with patch('modules.platform_services.admin_command_worker.subprocess.Popen', return_value=process) as launch, patch(
                'modules.platform_services.admin_command_worker._winapi.WaitForMultipleObjects', return_value=0
            ):
                self.assertEqual(jobs.execute(request), {'started': True, 'code': 3010})
            options = launch.call_args.kwargs
            self.assertEqual(options['creationflags'], subprocess.CREATE_NEW_CONSOLE)
            if visible:
                self.assertNotIn('stdout', options)
                self.assertNotIn('startupinfo', options)
            else:
                self.assertEqual(options['startupinfo'].wShowWindow, subprocess.SW_HIDE)
                self.assertEqual(options['stdout'], subprocess.DEVNULL)

    def test_msi_uses_system_installer_without_second_elevation(self):
        jobs = AdminCommandJobs(os.getpid())
        self.addCleanup(jobs.close)
        with tempfile.TemporaryDirectory() as directory:
            msi = Path(directory) / 'fixture.msi'
            msi.touch()
            process = MagicMock(_handle=123)
            process.wait.return_value = 0
            process.poll.return_value = 0
            with patch('modules.platform_services.admin_command_worker.subprocess.Popen', return_value=process) as launch, patch(
                'modules.platform_services.admin_command_worker._winapi.WaitForMultipleObjects', return_value=0
            ):
                jobs.execute({**self.request(), 'file': str(msi), 'args': '/qn'})
            self.assertIn('msiexec.exe', launch.call_args.args[0])
            self.assertIn('/i', launch.call_args.args[0])
            self.assertIn('/qn', launch.call_args.args[0])


class NativeSharedCommandTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='WinBox admin fixture ')
        self.root = Path(self.temporary.name)
        self.children = []
        self.launch_count = 0
        root = Path(__file__).resolve().parents[2]
        self.host_script = self.root / 'host.py'
        self.host_script.write_text(
            'import sys\n' + f'sys.path.insert(0, {str(root)!r})\n'
            + 'from modules.platform_services.firewall_session_transport import connect_parent\n'
            + 'from modules.platform_services.firewall_session_worker import serve_connection\n'
            + 'parent=int(sys.argv[2])\npipe=connect_parent(sys.argv[1],parent)\n'
            + 'try: serve_connection(pipe, parent_pid=parent)\nfinally: pipe.close()\n', encoding='utf-8')
        self.probe = self.root / 'probe.py'
        self.probe.write_text(
            'import ctypes,json,sys,os,time\nfrom pathlib import Path\n'
            + 'k=ctypes.WinDLL("kernel32",use_last_error=True)\n'
            + 'k.GetConsoleWindow.restype=ctypes.c_void_p\n'
            + 'h=k.GetConsoleWindow()\n'
            + 'Path(sys.argv[1]).write_text(json.dumps({"pid":os.getpid(),"cwd":os.getcwd(),"console":bool(h),"visible":bool(ctypes.windll.user32.IsWindowVisible(h))}))\n'
            + 'if len(sys.argv)>3: time.sleep(float(sys.argv[3]))\n'
            + 'raise SystemExit(int(sys.argv[2]))\n', encoding='utf-8')
        self.session = FirewallSession(self.launch)
        self.route = patch.object(session_service, 'request_firewall', side_effect=self.session.request)
        self.route.start()

    def launch(self, address, parent):
        self.launch_count += 1
        exe = Path(sys.executable).with_name('pythonw.exe')
        child = subprocess.Popen([str(exe), str(self.host_script), address, str(parent)],
                                 cwd=Path(__file__).resolve().parents[2], creationflags=subprocess.CREATE_NO_WINDOW)
        self.children.append(child)
        return SimpleNamespace(pid=child.pid, handle=int(child._handle), alive=lambda: child.poll() is None, close=lambda: None)

    def tearDown(self):
        self.session.close()
        self.route.stop()
        for child in self.children:
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
        self.temporary.cleanup()

    def execute(self, name, code=7, duration='0', timeout_ms=10000):
        args = subprocess.list2cmdline([str(self.probe), str(self.root / (name + '.json')), str(code), str(duration)])
        return elevation.run_elevated_update(sys.executable, args, timeout_ms, False, self.root)

    def wait_started(self, names, seconds=5):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if all((self.root / (name + '.json')).is_file() for name in names):
                return
            time.sleep(0.01)
        self.fail('Fixture commands did not start before the deadline')

    def test_three_commands_overlap_and_firewall_control_shares_one_host(self):
        self.assertTrue(self.session.request({'operation': 'self_test'})['success'])
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(self.execute, str(code), code, '1.5') for code in (7, 8, 9)]
            self.wait_started(['7', '8', '9'])
            self.assertTrue(all(not future.done() for future in futures))
            self.assertTrue(self.session.request({'operation': 'self_test'})['success'])
            self.assertEqual([future.result(timeout=8) for future in futures], [(True, 7), (True, 8), (True, 9)])
        self.assertEqual(self.launch_count, 1)
        for code in (7, 8, 9):
            info = json.loads((self.root / f'{code}.json').read_text())
            self.assertEqual(Path(info['cwd']), self.root)
            self.assertTrue(info['console'])
            self.assertFalse(info['visible'])

    def test_real_bat_preserves_arguments_directory_and_exit_code(self):
        bat = self.root / 'fixture.bat'
        bat.write_bytes(b'@echo off\r\ncd > current.txt\r\necho %1> argument.txt\r\nexit /b 23\r\n')
        args = '/d /s /c call ' + subprocess.list2cmdline([str(bat), 'fixture argument'])
        self.assertEqual(elevation.run_elevated_update('cmd.exe', args, 10000, False, self.root), (True, 23))
        self.assertEqual(Path((self.root / 'current.txt').read_text().strip()), self.root)
        self.assertIn('fixture argument', (self.root / 'argument.txt').read_text())
        self.assertEqual(self.execute('after', 0), (True, 0))
        self.assertEqual(self.launch_count, 1)

    def test_timeout_only_terminates_its_own_command_and_session_survives(self):
        self.assertTrue(self.session.request({'operation': 'self_test'})['success'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            long = pool.submit(self.execute, 'long', 4, '2')
            timeout = pool.submit(self.execute, 'timeout', 5, '60', 400)
            self.assertEqual(timeout.result(timeout=8), (True, 1460))
            self.assertEqual(long.result(timeout=8), (True, 4))
        self.assertTrue(self.session.request({'operation': 'self_test'})['success'])
        self.assertEqual(self.execute('after', 0), (True, 0))
        self.assertEqual(self.launch_count, 1)

    def test_parent_disconnect_cancels_active_command_and_host_exits(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(self.execute, 'cancelled', 6, '60')
            self.wait_started(['cancelled'])
            self.session.close()
            self.assertEqual(task.result(timeout=8), (True, 1223))
        self.children[0].wait(timeout=8)
        self.assertEqual(self.children[0].returncode, 0)


if __name__ == '__main__':
    unittest.main()
