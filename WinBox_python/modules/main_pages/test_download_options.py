"""下载设置、无形分隔条与手动下载的定向回归。"""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QPushButton, QStackedWidget
from modules import resources_rc
from modules.config_manager import DownloadConfigManager, ConfigManager
from modules.ui_scale_manager import UiScaleManager
from modules.main_pages.main_page_workspace import create_main_page_workspace
from modules.main_pages.base_page_styles import light_base_page_stylesheet, dark_base_page_stylesheet
from modules.main_pages.download.download_auto_action_coordinator import DownloadAutoActionCoordinator
from modules.main_pages.status_widget_factory import build_status_widget
from modules.settings_pages.download_settings_page import build_download_page
from modules.settings_window import SettingsWindow


class OptionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_saved_setting_reopen_and_discard(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = DownloadConfigManager(Path(tmp) / "download.ini")
            w = QWidget()
            w.pages = QStackedWidget(w)
            w.scale_manager = UiScaleManager()
            w.download_config_manager = manager
            w.download_config = manager.load()
            w._update_download_inputs = lambda: None
            build_download_page(w)
            SettingsWindow._load_download_values(w)
            self.assertTrue(w.auto_download_after_check.isChecked())
            w.auto_download_after_check.setChecked(False)
            SettingsWindow._save_download_values(w)
            w.download_config = manager.load()
            w.auto_download_after_check.setChecked(True)
            SettingsWindow._load_download_values(w)
            self.assertFalse(w.auto_download_after_check.isChecked())
            w.auto_download_after_check.setChecked(True)
            SettingsWindow._save_download_values(w, persist=False)
            # 取消编辑时重新加载原快照；未保存的值不能写入磁盘。
            w.download_config = manager.load()
            SettingsWindow._load_download_values(w)
            self.assertFalse(w.auto_download_after_check.isChecked())
            w.pages.deleteLater()

    def test_disable_cancels_download_countdown_and_blocks_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = QWidget(); page.download_manager = DownloadConfigManager(Path(tmp) / "download.ini")
            row = {"id": "item", "status": "ready_download"}
            page.row_by_id = {"item": row}; page._set_status = Mock()
            page._auto_download_single = Mock()
            c = DownloadAutoActionCoordinator(page); b = QPushButton(page)
            c.start_download(row, b)
            self.assertIn("item", c._entries)
            config = page.download_manager.load()
            config["download"]["auto_download_after_check"] = "false"
            page.download_manager.save(config)
            c.refresh_settings()
            self.assertFalse(c.download_enabled); self.assertEqual(c._entries, {})
            c.start_download(row, b)
            self.assertEqual(c._entries, {})
            c._tick("item")
            page._auto_download_single.assert_not_called()
            page.deleteLater()

    def test_manual_button_and_no_auto_cancel_control(self):
        start = Mock(); download = Mock()
        row = {"id": "item", "status": "ready_download", "node": {}, "download_mode": "direct"}
        frame = build_status_widget(row, None, True, UiScaleManager(), ConfigManager(),
                                    {"auto_download_enabled": False, "start_auto_download": start,
                                     "download_single": download})
        buttons = frame.findChildren(QPushButton)
        self.assertEqual([b.text() for b in buttons], ["下载"])
        start.assert_not_called()
        buttons[0].click(); download.assert_called_once_with("item")
        frame.deleteLater()

    def test_workspace_drag_both_themes_all_scales(self):
        for light in (False, True):
            for level in (100, 125, 150, 175):
                with self.subTest(light=light, level=level):
                    scale = UiScaleManager(level)
                    page = QWidget(); workspace = create_main_page_workspace(page)
                    page.setStyleSheet(light_base_page_stylesheet("", scale) if light else dark_base_page_stylesheet(scale))
                    page.resize(scale.px(1000), scale.px(400)); page.show(); self.app.processEvents()
                    splitter = workspace.splitter; before = splitter.sizes()
                    handle = splitter.handle(1); origin = handle.rect().center()
                    QTest.mousePress(handle, Qt.LeftButton, pos=origin)
                    QTest.mouseMove(handle, origin + __import__("PySide6.QtCore", fromlist=["QPoint"]).QPoint(-60, 0))
                    QTest.mouseRelease(handle, Qt.LeftButton, pos=origin)
                    self.app.processEvents()
                    self.assertGreater(splitter.sizes()[1], before[1])
                    self.assertEqual(handle.cursor().shape(), Qt.SplitHCursor)
                    self.assertIn("background: transparent; border: none; image: none;", page.styleSheet())
                    self.assertFalse(splitter.childrenCollapsible())
                    page.close(); page.deleteLater()

    def test_script_icon_is_distinct_and_available(self):
        code = QPixmap(":/icons/images/icons/cil-code.png")
        settings = QPixmap(":/icons/images/icons/cil-settings.png")
        self.assertFalse(code.isNull()); self.assertFalse(settings.isNull())
        self.assertNotEqual(code.toImage(), settings.toImage())


if __name__ == "__main__":
    unittest.main()
