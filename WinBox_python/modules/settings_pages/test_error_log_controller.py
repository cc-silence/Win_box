"""设置导出交互、旧导出回归及业务错误接线。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile
import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget, QStackedWidget, QVBoxLayout
from modules.test_ui_scaling import test_application
from modules.ui_scale_manager import UiScaleManager
from modules.error_logs import ErrorLogStore, ErrorFileHandler
from modules.log_services import LogExportService
from modules.error_log_bridge import connect_capture_errors, connect_download_errors, connect_update_errors


class Window(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.pages = QStackedWidget(self)
        self.scale_manager = UiScaleManager(100)
        self.scale_manager.publish(self)
        self._get_save_file_name = Mock(return_value=("", ""))
        self._show_message_dialog = Mock()
        QVBoxLayout(self).addWidget(self.pages)

    def _setup_theme_combo(self, _light):
        self.theme_combo.addItem("Default")


class ExportUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = ErrorLogStore(self.root / "errors")
        self.owner = QWidget()
        self.window = Window(self.owner)
        from modules.settings_pages.global_settings_page import build_global_page
        self.page = build_global_page(self.window)
        self.window.pages.addWidget(self.page)
        self.addCleanup(self.owner.deleteLater)

    def wait_for_service(self, service):
        deadline = time.monotonic() + 5
        while service.active and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertFalse(service.active, "Export did not finish")

    def test_cancel_and_empty_then_real_export_restore_button(self):
        button = self.window.export_error_logs_btn
        button.click()
        self.assertTrue(button.isEnabled())
        service = self.owner.log_export_service
        self.assertFalse(service.active)
        destination = self.root / "errors.zip"
        self.window._get_save_file_name.return_value = (str(destination), "ZIP")
        with patch("modules.error_log_hooks.current_error_logs", return_value=self.store):
            button.click()
            self.wait_for_service(service)
        self.assertFalse(destination.exists())
        self.assertTrue(button.isEnabled())
        self.assertIn("没有", self.window._show_message_dialog.call_args.args[-1])
        self.store.append("previous session failure")
        with patch("modules.error_log_hooks.current_error_logs", return_value=self.store):
            button.click()
            self.assertFalse(button.isEnabled())
            self.wait_for_service(service)
        self.assertTrue(button.isEnabled())
        with zipfile.ZipFile(destination) as archive:
            self.assertIsNone(archive.testzip())
            self.assertTrue(any(b"previous session failure" in archive.read(n) for n in archive.namelist()))

    def test_existing_info_export_still_works(self):
        service = LogExportService(self.owner)
        destination = self.root / "information.zip"
        self.assertTrue(service.start(destination=destination, category="test", entries=(("ordinary progress", "info"),)))
        self.wait_for_service(service)
        with zipfile.ZipFile(destination) as archive:
            self.assertIn(b"ordinary progress", archive.read("information.txt"))
            self.assertIsNone(archive.testzip())

    def test_busy_export_not_started_twice(self):
        service = LogExportService(self.owner)
        self.owner.log_export_service = service
        self.assertTrue(service.start(destination=self.root / "other.zip", category="test", entries=()))
        self.window.export_error_logs_btn.click()
        self.window._get_save_file_name.assert_not_called()
        self.assertIn("已有", self.window._show_message_dialog.call_args.args[-1])
        self.wait_for_service(service)

    def test_shared_button_theme_and_narrow_layout(self):
        from modules.config_manager import ConfigManager
        from modules.dialog_theme import build_base_stylesheet
        config = ConfigManager(self.root / "settings.ini")
        self.owner.resize(780, 580)
        self.owner.show()
        self.window.resize(760, 560)
        for light in (False, True):
            self.window.setStyleSheet(build_base_stylesheet(config, light, scale_manager=self.window.scale_manager))
            self.window.show()
            self.page.ensureWidgetVisible(self.window.export_error_logs_btn)
            self.app.processEvents()
            button = self.window.export_error_logs_btn
            self.assertEqual(button.objectName(), "settingsToolbarButton")
            self.assertTrue(button.isVisible())
            self.assertGreater(button.width(), button.fontMetrics().horizontalAdvance(button.text()))
            self.assertTrue(self.page.viewport().rect().contains(button.mapTo(self.page.viewport(), button.rect().center())))
            image = self.window.grab()
            self.assertFalse(image.isNull())
            target = Path("../.tmp/error-log-qa")
            target.mkdir(parents=True, exist_ok=True)
            image.save(str(target / ("settings-light.png" if light else "settings-dark.png")))
        self.window.hide()


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def test_service_errors_survive_without_any_pages(self):
        class Messages(QObject):
            messageGenerated = Signal(str, str)
            settingsMessageGenerated = Signal(str, str)
            windowsMessageGenerated = Signal(str, str)
            failureDetail = Signal(str)
            engineError = Signal(str)
            engineStartFailed = Signal(str)
            taskFailed = Signal(object)
            finished = Signal(str, bool, str, str, list)
        with tempfile.TemporaryDirectory() as root:
            store = ErrorLogStore(root)
            handler = ErrorFileHandler(store)
            logging.getLogger().addHandler(handler)
            try:
                capture, signals, terminal, download, update = [Messages() for _ in range(5)]
                capture.router_signals, capture.router_terminal = signals, terminal
                connect_capture_errors(capture)
                connect_download_errors(download)
                connect_update_errors(update)
                capture.messageGenerated.emit("successful progress", "success")
                signals.messageGenerated.emit("install failure", "error")
                capture.settingsMessageGenerated.emit("login failure", "error")
                terminal.failureDetail.emit("terminal failure")
                download.taskFailed.emit(SimpleNamespace(software_name="demo", error_message="download failure"))
                update.finished.emit("id", True, "successful update", "", [])
                update.finished.emit("id", False, "update failure", "", [])
                text = "\n".join(p.read_text("utf-8") for p, _ in store.files())
                for message in ("install failure", "login failure", "terminal failure", "download failure", "update failure"):
                    self.assertIn(message, text)
                self.assertNotIn("successful", text)
            finally:
                logging.getLogger().removeHandler(handler)
                handler.close()


if __name__ == "__main__":
    unittest.main()
