"""日志入口隔离验证；只使用临时目录，不执行更新或安装器。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .update_logging import create_update_log, write_update_log
from .update_workspace import ensure_update_workspace
from user_scripts.update.diagnostic_paths import diagnostic_log_path


class LoggingPolicyTests(unittest.TestCase):
    """核对日志临时路径与恢复工作区的独立身份。"""

    def test_update_logs_do_not_prune_old_files_or_move_workspace(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = root / "persistent-work"
            config = {"workspace_dir": str(workspace)}
            self.assertEqual(ensure_update_workspace(config, "fixture"), workspace)
            checkpoint = workspace / "restore.fixture"
            checkpoint.write_bytes(b"persistent state")
            with patch("modules.update_services.update_logging.tempfile.gettempdir", return_value=str(root / "temp")):
                first = create_update_log(config, "fixture", "synthetic", root / "package")
                first.write_bytes(b"old diagnostic")
                second = create_update_log(config, "fixture", "synthetic", root / "package")
                write_update_log(config, "synthetic failure")
            self.assertNotEqual(first, second)
            self.assertTrue(second.is_relative_to(root / "temp"))
            self.assertEqual(first.read_bytes(), b"old diagnostic")
            self.assertEqual(checkpoint.read_bytes(), b"persistent state")
            self.assertEqual(config["workspace_dir"], str(workspace))

    def test_script_and_ui_share_diagnostic_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary) / "persistent-work"
            path = diagnostic_log_path(workspace, "fixture.log")
            self.assertEqual(path, diagnostic_log_path(str(workspace), "fixture.log"))
            self.assertNotEqual(path, diagnostic_log_path(workspace / "other", "fixture.log"))
            self.assertTrue(path.is_relative_to(Path(tempfile.gettempdir()) / "WinBox" / "diagnostics"))
            self.assertFalse(workspace.exists())
            for name in ("../escape.log", "C:escape.log", ""):
                with self.assertRaises(ValueError):
                    diagnostic_log_path(workspace, name)

    def test_download_debug_does_not_open_files(self):
        from modules.main_pages.download.download_debug import log
        with patch("builtins.open", side_effect=AssertionError("No debug file")), patch.object(
                Path, "open", side_effect=AssertionError("No debug file")):
            log("synthetic download diagnostic")


if __name__ == "__main__":
    unittest.main()
