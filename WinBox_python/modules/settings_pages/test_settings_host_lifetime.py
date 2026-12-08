"""嵌入设置页销毁后，隐藏的设置控制窗口也必须释放。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from modules import settings_window
from modules.settings_pages.settings_page_host import SettingsPageHost
from modules.test_ui_scaling import test_application


class SettingsHostLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        for name in ("ConfigManager", "DownloadConfigManager", "SoftwareItemsConfigManager",
                     "UpdateSettingsManager", "ProxyConfigManager", "QuickSettingsManager",
                     "CommandItemsManager", "ShortcutFilesManager"):
            manager_type = getattr(settings_window, name)
            suffix = ".ini" if name in ("ConfigManager", "DownloadConfigManager") else ".json"
            manager = manager_type(root / (name + suffix))
            self.stack.enter_context(patch.object(settings_window, name, return_value=manager))
        self.main_window = QWidget()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.main_window.deleteLater()
        self.flush_deletes()

    @staticmethod
    def flush_deletes():
        # host.destroyed 可再次安排隐藏窗口的 DeferredDelete，分两轮处理。
        for _ in range(2):
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_rebuilding_host_releases_hidden_controllers_and_their_children(self):
        old_controllers = []
        old_frames = []
        for _ in range(4):
            host = SettingsPageHost(self.main_window)
            controller = host.settings_window
            controller._select_category(6, animate=False)
            old_controllers.append(controller)
            old_frames.append(controller.window_frame)
            host.hide()
            host.deleteLater()
            self.flush_deletes()
            self.assertFalse(isValid(host))
            self.assertTrue(isValid(self.main_window))
            self.assertTrue(all(not isValid(item) for item in old_controllers))
            self.assertTrue(all(not isValid(item) for item in old_frames))
            self.assertEqual(self.main_window.findChildren(settings_window.SettingsWindow), [])

    def test_explicit_idle_release_and_host_cleanup_can_be_combined(self):
        host = SettingsPageHost(self.main_window)
        controller = host.settings_window
        host.deleteLater()
        controller.hide()
        controller.deleteLater()
        self.flush_deletes()
        self.assertFalse(isValid(controller))
        self.assertFalse(isValid(host))
        self.assertEqual(self.main_window.findChildren(settings_window.SettingsWindow), [])

    def test_cancel_and_reopen_keep_host_and_automatically_saved_scale_alive(self):
        host = SettingsPageHost(self.main_window)
        controller = host.settings_window
        self.addCleanup(host.deleteLater)
        controller.ui_scale_combo.setCurrentIndex(3)
        expected_scale = controller.ui_scale_combo.currentData()
        self.assertEqual(expected_scale, 175)
        controller.reject()
        controller.prepare_for_open()
        self.assertTrue(isValid(host))
        self.assertTrue(isValid(controller))
        self.assertEqual(controller.ui_scale_combo.currentData(), expected_scale)
        self.assertEqual(controller.config_manager.load().getint("ui", "scale"), expected_scale)


if __name__ == "__main__":
    unittest.main()
