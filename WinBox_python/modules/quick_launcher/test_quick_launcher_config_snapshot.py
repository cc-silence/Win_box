"""快捷启动弹窗复用单次配置读取且每次刷新获取最新数据的回归测试。"""

import configparser
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from modules.config_services.command_items_manager import CommandItemsManager
from modules.config_services.shortcut_files_manager import ShortcutFilesManager
from modules.quick_launcher import quick_launcher_dialog as launcher


class QuickLauncherConfigSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory(
            prefix="quick-launcher-config-"))
        directory = Path(directory)
        self.config_path = directory / "shortcut_files.json"
        self.file_manager = ShortcutFilesManager(self.config_path)
        self.file_manager.save(self.config("before"))
        command_path = directory / "command_items.json"
        self.stack.enter_context(patch.object(
            launcher, "CommandItemsManager", side_effect=lambda: CommandItemsManager(command_path)))
        self.stack.enter_context(patch.object(
            launcher, "ShortcutFilesManager", return_value=self.file_manager))
        runtime_config = configparser.ConfigParser()
        runtime_config.read_dict({"ui": {"scale": "100", "font": "default"}, "launcher": {}})
        runtime = SimpleNamespace(config_manager=SimpleNamespace(load=lambda: runtime_config), main_window=None)
        self.dialog = launcher.QuickLauncherDialog(runtime)
        self.addCleanup(self.dispose)

    @staticmethod
    def config(item_id):
        return {"version": 1, "root_order": [item_id], "groups": [], "items": [
            {"id": item_id, "name": item_id, "target_type": "file", "target_path": "not-opened.txt",
             "icon_path": "", "notes": ""}]}

    def dispose(self):
        if isValid(self.dialog):
            self.dialog.close_for_application_exit()
            self.dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_each_popup_refresh_reads_once_sees_external_update_and_does_not_write(self):
        read_text = Path.read_text
        with patch.object(Path, "read_text", autospec=True, side_effect=read_text) as read:
            before = self.config_path.read_bytes()
            self.dialog.reload_items()
            read.assert_called_once_with(self.config_path, encoding="utf-8")
            self.assertEqual(self.config_path.read_bytes(), before)
            self.assertEqual(set(self.dialog.file_items), {"before"})

            self.config_path.write_text(json.dumps(self.config("external")), encoding="utf-8")
            external_update = self.config_path.read_bytes()
            read.reset_mock()
            with patch.object(self.dialog, "_activate_only_dialog"):
                self.dialog.toggle_visibility()
            read.assert_called_once_with(self.config_path, encoding="utf-8")
            self.assertEqual(set(self.dialog.file_items), {"external"})
            self.assertEqual(self.config_path.read_bytes(), external_update)


if __name__ == "__main__":
    unittest.main(verbosity=2)
