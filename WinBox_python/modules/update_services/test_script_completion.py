"""交互脚本结束判定回归；不运行真实火狐安装或修改用户浏览器。"""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from modules.update_services import strategy_executor as strategy
from modules.update_services import script_completion as completion


class CompletionTests(unittest.TestCase):
    def test_requires_current_explicit_receipt_and_interrupt_code(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / completion.COMPLETION_FILE
            for value in (b"", b"failed", b"completed" * 10):
                marker.write_bytes(value)
                self.assertFalse(completion.completed_before_interrupt(3221225786, root))
            marker.write_bytes(b"completed\r\n")
            self.assertTrue(completion.completed_before_interrupt(3221225786, root))
            self.assertTrue(completion.completed_before_interrupt(-1073741510, root))
            self.assertFalse(completion.completed_before_interrupt(1, root))
            completion.reset_script_completion(root)
            self.assertFalse(completion.completed_before_interrupt(3221225786, root))

    def test_closed_window_after_completion_succeeds_for_admin_and_normal(self):
        for admin in (False, True):
            with self.subTest(admin=admin), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                script = root / "fixture.bat"
                script.write_bytes(b"@echo off\r\nchoice /c yn\r\n")
                config = {"update_script": str(script), "update_script_type": "bat", "require_admin": admin}
                def execute(*args, **kwargs):
                    (root / completion.COMPLETION_FILE).write_bytes(b"completed\r\n")
                    return (True, 3221225786) if admin else subprocess.CompletedProcess([], 3221225786)
                with patch.object(strategy, "ensure_update_workspace", return_value=root), patch.object(
                    strategy, "run_elevated", side_effect=execute
                ), patch.object(strategy, "run_visible_script", side_effect=execute):
                    success, message = strategy.StrategyExecutor._run_custom_script(root / "package", config, "fixture")
                self.assertTrue(success)

    def test_old_executable_or_stale_receipt_cannot_hide_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "fixture.bat"
            script.write_bytes(b"@echo off\r\nchoice /c yn\r\n")
            old_executable = root / "old.exe"
            old_executable.touch()
            (root / completion.COMPLETION_FILE).write_bytes(b"completed")
            config = {"update_script": str(script), "update_script_type": "bat", "restart_exe": str(old_executable)}
            with patch.object(strategy, "ensure_update_workspace", return_value=root), patch.object(
                strategy, "run_visible_script", return_value=subprocess.CompletedProcess([], 3221225786)
            ):
                success, _ = strategy.StrategyExecutor._run_custom_script(root / "package", config, "fixture")
            self.assertFalse(success)
            self.assertFalse((root / completion.COMPLETION_FILE).exists())

    def test_real_firefox_script_preserves_gbk_crlf_and_checks_before_marking(self):
        root = Path(__file__).resolve().parents[2] / "user_scripts/update"
        script = next(p for p in root.glob("*ESR*.bat") if len(p.read_bytes()) > 100000)
        raw = script.read_bytes()
        text = raw.decode("gbk")
        self.assertEqual(text.encode("gbk"), raw)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertEqual(text.count('winbox-update-completed.txt'), 2)
        self.assertIn('if not defined WINBOX_FIREFOX_UPDATED exit /b 1', text)
        self.assertIn('xcopy /e /y /q core "C:\\software\\simproxy\\firefox"\r\nif errorlevel 1 exit /b 1', text)
        self.assertIn('call :exfirefox\r\nif errorlevel 1 exit /b 1', text)
        self.assertIn('timeout /t 5\r\nexit /b 0\r\n\r\n:check', text)

    def test_actual_bat_early_selftest_exits_without_installing(self):
        from modules.platform_services.runtime import background_script_options
        root = Path(__file__).resolve().parents[2] / "user_scripts/update"
        script = next(p for p in root.glob("*ESR*.bat") if len(p.read_bytes()) > 100000)
        result = subprocess.run(
            "cmd.exe /d /s /c call " + subprocess.list2cmdline([str(script), "--winbox-self-test"]),
            capture_output=True, timeout=10, **background_script_options(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
