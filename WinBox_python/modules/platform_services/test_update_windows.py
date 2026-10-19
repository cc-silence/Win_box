"""Update background process regression, without installs or firewall mutations."""
import ctypes
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.platform_services import runtime
from modules.platform_services import elevated_process_kill as kill
from modules.platform_services import local_gpo_firewall as gpo
from modules.update_services import archive_extractor as archive
from modules.update_services import strategy_executor as strategy


class UpdateWindowTests(unittest.TestCase):
    def test_source_worker_and_frozen_selection(self):
        with patch.object(runtime.sys, 'frozen', False, create=True):
            self.assertEqual(runtime.windowless_worker_executable().name.lower(), 'pythonw.exe')
            with patch.object(Path, 'is_file', return_value=False):
                with self.assertRaises(FileNotFoundError):
                    runtime.windowless_worker_executable()
        with patch.object(runtime.sys, 'frozen', True, create=True):
            self.assertEqual(runtime.windowless_worker_executable(), Path(sys.executable))

    def test_real_source_worker_has_no_console(self):
        with tempfile.TemporaryDirectory(prefix='WinBox window test ') as directory:
            root = Path(directory)
            script = root / 'probe.py'
            result = root / 'result.json'
            script.write_text(
                "import ctypes,json,sys;from pathlib import Path\n"
                "k=ctypes.WinDLL('kernel32');k.GetConsoleWindow.restype=ctypes.c_void_p\n"
                "Path(sys.argv[1]).write_text(json.dumps({'console':k.GetConsoleWindow()}))\n",
                encoding='utf-8')
            completed = subprocess.run(
                [str(runtime.windowless_worker_executable()), str(script), str(result)],
                timeout=10)
            self.assertEqual(completed.returncode, 0)
            self.assertFalse(json.loads(result.read_text())['console'])

    def test_real_empty_kill_entry_uses_gui_host(self):
        def launch(executable, arguments, **options):
            self.assertEqual(Path(executable).name.lower(), 'pythonw.exe')
            self.assertFalse(options['show_window'])
            args = [item.strip('"') for item in shlex.split(arguments, posix=False)]
            completed = subprocess.run([str(executable), *args], timeout=10,
                                       cwd=options['working_directory'])
            return True, completed.returncode
        with patch.object(kill, 'run_elevated', side_effect=launch):
            # Empty request executes the actual early main.py branch, kills nothing.
            self.assertEqual(kill._launch_hidden_worker([]), (True, 0))

    def test_firewall_session_preserves_public_result_and_timeout(self):
        request = {'operation': 'self_test'}
        with patch('modules.platform_services.firewall_session.request_firewall', return_value={'success': True}) as session:
            self.assertTrue(gpo.run_elevated_request(request, 150000)['success'])
            session.assert_called_once_with(request, 150000)
        with patch('modules.platform_services.firewall_session.request_firewall', return_value={'success': False}):
            self.assertFalse(gpo.run_elevated_request(request)['success'])
        with patch.object(kill, 'run_elevated', return_value=(False, 1223)):
            self.assertEqual(kill._launch_hidden_worker([]), (False, 1223))

    def test_frozen_firewall_host_remains_main_executable(self):
        from modules.platform_services.firewall_session_host import host_command
        with patch.object(runtime.sys, 'frozen', True, create=True):
            executable, args, workdir = host_command('fixture', 123)
        self.assertEqual(executable, Path(sys.executable))
        self.assertEqual(args[0], '--firewall-session')

    def test_shortcut_and_archive_console_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'Desktop').mkdir()
            target = root / 'program.exe'
            target.touch()
            with patch.object(Path, 'home', return_value=root), patch.object(
                    strategy.subprocess, 'run') as run:
                strategy.create_desktop_shortcut({
                    'create_shortcut': True, 'shortcut_exe': str(target)})
                self.assertEqual(run.call_args.kwargs['creationflags'],
                                 runtime.subprocess_creationflags())
            with patch.object(archive, 'resolve_7zip_executable', return_value=Path('7z.exe')), patch.object(
                    archive.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
                self.assertTrue(archive.extract_archive(root / 'fixture.rar', root / 'out'))
                self.assertEqual(run.call_args.kwargs['creationflags'],
                                 runtime.subprocess_creationflags())

    def test_installer_result_and_visible_uac_contract_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            installer = Path(directory) / 'fixture.exe'
            with patch.object(strategy.subprocess, 'run',
                              return_value=subprocess.CompletedProcess([], 3010, '', '')) as run:
                success, _ = strategy.StrategyExecutor._run_installer(installer, {}, 'fixture')
                self.assertTrue(success)
                self.assertEqual(run.call_args.kwargs['creationflags'],
                                 runtime.subprocess_creationflags())
            with patch.object(strategy, 'run_elevated', return_value=(True, 3010)) as elevated:
                self.assertTrue(strategy.StrategyExecutor._run_installer(
                    installer, {'require_admin': True}, 'fixture')[0])
                self.assertNotIn('show_window', elevated.call_args.kwargs)


if __name__ == '__main__':
    unittest.main()
