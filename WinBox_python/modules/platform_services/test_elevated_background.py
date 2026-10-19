"""后台命令窗口回归：只执行自建探针，不安装软件、不触发真实 UAC。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.platform_services import elevated_background_command as background
from modules.platform_services import windows_uac as uac
from modules.platform_services import runtime


class HiddenCommandTests(unittest.TestCase):
    def test_platform_detection_never_starts_commands(self):
        for platform_name, expected in [("win32", runtime.WINDOWS), ("linux", runtime.LINUX),
                                        ("darwin", runtime.MACOS), ("unknown", runtime.UNKNOWN)]:
            runtime.current_os.cache_clear()
            with patch.object(runtime.sys, "platform", platform_name), patch.object(
                subprocess, "check_output", side_effect=AssertionError("must not start commands")
            ):
                self.assertEqual(runtime.current_os(), expected)
        runtime.current_os.cache_clear()

    def test_background_console_routed_visible_script_and_installer_unchanged(self):
        with patch.object(background, "run_hidden_elevated", return_value=(True, 7)) as hidden, patch.object(
            uac, "_run_elevated_direct", return_value=(True, 0)
        ) as direct:
            self.assertEqual(uac.run_elevated("cmd.exe", "/c fixture", show_window=False), (True, 7))
            hidden.assert_called_once()
            direct.assert_not_called()
            uac.run_elevated("cmd.exe", "/c interactive", show_window=True)
            uac.run_elevated("installer.exe", "/S", show_window=False)
            self.assertEqual(direct.call_count, 2)

    def test_cancel_keeps_real_code_and_removes_request(self):
        request = []
        def cancel(exe, args, **kwargs):
            import shlex
            parts = [s.strip('"') for s in shlex.split(args, posix=False)]
            index = parts.index(background.WORKER_ARG)
            request.append(Path(parts[index + 1]))
            return False, 1223
        self.assertEqual(background.run_hidden_elevated("cmd.exe", "/c exit 0", 10000, None, cancel), (False, 1223))
        self.assertFalse(request[0].exists())

    def test_frozen_worker_and_result_contract(self):
        def launch(exe, args, **kwargs):
            import shlex
            parts = [s.strip('"') for s in shlex.split(args, posix=False)]
            self.assertEqual(parts[0], background.WORKER_ARG)
            self.assertFalse(kwargs["show_window"])
            Path(parts[2]).write_text(json.dumps({"started": True, "code": 3010}), encoding="utf-8")
            return True, 0
        with patch.object(background.sys, "frozen", True, create=True):
            self.assertEqual(background.run_hidden_elevated("cmd.exe", "/c fixture", 10000, None, launch), (True, 3010))

    @staticmethod
    def launch_without_uac(exe, args, **kwargs):
        completed = subprocess.run(
            subprocess.list2cmdline([exe]) + " " + args, cwd=kwargs["working_directory"],
            timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return True, completed.returncode

    def test_real_main_worker_and_descendants_keep_console_invisible(self):
        with tempfile.TemporaryDirectory(prefix="WinBox hidden fixture ") as directory:
            root = Path(directory)
            probe = root / "probe.py"
            result = root / "result.json"
            probe.write_text(
                "import ctypes,json,sys,subprocess\nfrom pathlib import Path\n"
                "k=ctypes.WinDLL('kernel32');k.GetConsoleWindow.restype=ctypes.c_void_p\n"
                "h=k.GetConsoleWindow();visible=bool(ctypes.windll.user32.IsWindowVisible(h))\n"
                "if len(sys.argv)==2:\n"
                " subprocess.run([sys.executable,__file__,sys.argv[1],'child'],check=True,timeout=5)\n"
                " value=json.loads(Path(sys.argv[1]).read_text())\n"
                " value['parent_visible']=visible\n"
                " value['parent_console']=bool(h)\n"
                "else:value={'child_visible':visible,'child_console':bool(h)}\n"
                "Path(sys.argv[1]).write_text(json.dumps(value))\n",
                encoding="utf-8",
            )
            args = subprocess.list2cmdline([str(probe), str(result)])
            outcome = background.run_hidden_elevated(
                runtime.windowless_worker_executable(), args, 10000, root, self.launch_without_uac,
            )
            self.assertEqual(outcome, (True, 0))
            value = json.loads(result.read_text())
            self.assertTrue(value["parent_console"])
            self.assertTrue(value["child_console"])
            self.assertFalse(value["parent_visible"])
            self.assertFalse(value["child_visible"])

    def test_real_bat_exitcode_and_working_directory(self):
        with tempfile.TemporaryDirectory(prefix="WinBox BAT fixture ") as directory:
            root = Path(directory)
            bat = root / "fixture.bat"
            bat.write_bytes(b"@echo off\r\ncd > current.txt\r\nexit /b 7\r\n")
            outcome = background.run_hidden_elevated(
                "cmd.exe", "/d /s /c call " + subprocess.list2cmdline([str(bat)]),
                10000, root, self.launch_without_uac,
            )
            self.assertEqual(outcome, (True, 7))
            self.assertEqual(Path((root / "current.txt").read_text().strip()), root)

    def test_normal_python_and_bat_updates_keep_child_console_hidden(self):
        from modules.update_services import strategy_executor as strategy
        with tempfile.TemporaryDirectory(prefix="WinBox ordinary fixture ") as directory:
            root = Path(directory)
            result = root / "visibility.json"
            script = root / "probe.py"
            script.write_text(
                "import ctypes,json\nfrom pathlib import Path\n"
                "k=ctypes.WinDLL('kernel32');k.GetConsoleWindow.restype=ctypes.c_void_p\n"
                "h=k.GetConsoleWindow()\n"
                f"Path({str(result)!r}).write_text(json.dumps({{'visible':bool(ctypes.windll.user32.IsWindowVisible(h)),'console':bool(h)}}))\n",
                encoding="utf-8",
            )
            config = {"update_script": str(script), "update_script_type": "python", "require_admin": False}
            with patch.object(strategy, "ensure_update_workspace", return_value=root):
                self.assertTrue(strategy.StrategyExecutor._run_custom_script(root / "package", config, "fixture")[0])
            value = json.loads(result.read_text())
            self.assertTrue(value["console"])
            self.assertFalse(value["visible"])
            result.unlink()
            command = "cmd.exe /d /s /c " + subprocess.list2cmdline([sys.executable, str(script)])
            completed = strategy.StrategyExecutor._run_bat_streaming(command, root, timeout=10)
            self.assertEqual(completed.returncode, 0)
            value = json.loads(result.read_text())
            self.assertTrue(value["console"])
            self.assertFalse(value["visible"])

    def test_parallel_hidden_workers_keep_results_separate(self):
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory(prefix="WinBox parallel fixture ") as directory:
            root = Path(directory)
            def execute(code):
                workspace = root / str(code)
                workspace.mkdir()
                return background.run_hidden_elevated(
                    "cmd.exe", f"/d /c exit {code}", 10000, workspace, self.launch_without_uac,
                )
            with ThreadPoolExecutor(max_workers=3) as workers:
                self.assertEqual(list(workers.map(execute, [7, 8, 9])), [(True, 7), (True, 8), (True, 9)])



if __name__ == "__main__":
    unittest.main()
