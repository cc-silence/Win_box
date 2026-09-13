"""CUDA 明确确认、配置重开与明暗主题的局部离屏验收。"""

import os
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal, QEvent, Qt
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionButton
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.common_widgets.common_dialogs import ConfirmDialog
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.crack_services.models import CrackDevice, CrackSnapshot
from ..capture_page_styles import CapturePageStyleManager
from .crack_settings_page import CrackSettingsPage


class DeviceService(QObject):
    """仅提供页面订阅契约，不构造主窗口或启动后台任务。"""
    devicesChanged = Signal(object)
    snapshotChanged = Signal(object)

    def __init__(self):
        super().__init__()
        self.snapshot = CrackSnapshot(devices=(
            CrackDevice("1", "NVIDIA Test", "gpu", "CUDA", pci_address="01:00.0"),
            CrackDevice("2", "NVIDIA Test", "gpu", "OpenCL", pci_address="01:00.0"),
            CrackDevice("3", "AMD Radeon", "gpu", "OpenCL", pci_address="02:00.0")))
        self.is_busy = False


class CudaSettingsTests(unittest.TestCase):
    """用户点击才确认，取消保持 false，重建只回放持久偏好。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = CaptureSettingsManager(Path(self.temp.name) / "settings.json")
        self.service = DeviceService()
        self.page = CrackSettingsPage(self.service, self.manager.load()["crack"])
        self.page.settingsChanged.connect(self.save)

    def save(self):
        self.manager.save({"crack": self.page.collect_settings()})

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.service.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.temp.cleanup()

    def test_default_filters_duplicates_and_selection_saves_identity(self):
        self.assertFalse(self.page.use_cuda.isChecked())
        self.assertEqual(self.page.gpu_combo.count(), 3)
        self.assertNotIn("CUDA", self.page.gpu_combo.itemText(1))
        self.page.gpu_combo.setCurrentIndex(1)
        saved = self.manager.load()["crack"]
        self.assertEqual(saved["gpu_device"], "2")
        self.assertEqual(saved["gpu_identity"], "0000:01:00.0|nvidia")
        self.assertEqual(saved["gpu_backend"], "opencl")

    def test_accept_reload_cpu_retains_preference_without_reconfirming(self):
        self.page.gpu_combo.setCurrentIndex(1)
        with patch.object(ConfirmDialog, "exec", return_value=ConfirmDialog.Accepted) as confirm:
            self.page.use_cuda.click()
            self.assertTrue(self.manager.load()["crack"]["use_cuda"])
            self.assertEqual(self.page.gpu_combo.currentData(), "")
            self.assertEqual(self.page.gpu_combo.count(), 1)
            self.page.load_settings(self.manager.load()["crack"])
            self.page.cpu_radio.click()
            self.assertFalse(self.page.use_cuda.isEnabled())
            self.assertTrue(self.page.collect_settings()["use_cuda"])
            self.page.load_settings(self.manager.load()["crack"])
            rebuilt = CrackSettingsPage(self.service, self.manager.load()["crack"])
            self.assertTrue(rebuilt.use_cuda.isChecked())
            rebuilt.deleteLater()
            confirm.assert_called_once()
            self.page.gpu_radio.click()
            self.assertTrue(self.page.use_cuda.isEnabled())
            self.page.use_cuda.click()
            self.assertFalse(self.manager.load()["crack"]["use_cuda"])
            confirm.assert_called_once()

    def test_cancel_during_dialog_and_reload_stay_false(self):
        def reject(dialog):
            self.assertIsInstance(dialog, FramelessDialog)
            self.assertFalse(self.page.collect_settings()["use_cuda"])
            self.assertTrue(dialog.styleSheet())
            return ConfirmDialog.Rejected
        with patch.object(ConfirmDialog, "exec", reject):
            self.page.use_cuda.click()
        self.assertFalse(self.page.use_cuda.isChecked())
        self.assertFalse(self.manager.load()["crack"]["use_cuda"])
        with patch.object(ConfirmDialog, "exec") as confirm:
            self.page.load_settings(self.manager.load()["crack"])
            confirm.assert_not_called()

    def test_fallback_probe_rebinds_selected_card_and_rebuilds_without_prompt(self):
        settings = {"use_cuda": True, "gpu_device": "1", "gpu_backend": "cuda", "gpu_identity": "0000:01:00.0|nvidia"}
        self.page.load_settings(settings)
        devices = (CrackDevice("7", "NVIDIA Test", "gpu", "OpenCL", pci_address="01:00.0"),)
        self.service.snapshot = replace(self.service.snapshot, devices=devices, gpu_requested_cuda=True)
        self.service.devicesChanged.emit(devices)
        self.assertEqual(self.page.gpu_combo.currentData(), "7")
        saved = self.manager.load()["crack"]
        self.assertTrue(saved["use_cuda"])
        self.assertEqual(saved["gpu_backend"], "opencl")
        with patch.object(ConfirmDialog, "exec") as confirm:
            rebuilt = CrackSettingsPage(self.service, saved)
            self.assertEqual(rebuilt.gpu_combo.currentData(), "7")
            self.assertTrue(rebuilt.use_cuda.isChecked())
            rebuilt.deleteLater()
            confirm.assert_not_called()

    def test_theme_small_width_and_actual_checkbox_indicator(self):
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        self.page.show()
        for light in (False, True):
            self.page.setStyleSheet(styles._capture_stylesheet(light))
            for width in (640, 760, 1100):
                self.page.resize(width, 600)
                self.app.processEvents()
                checkbox = self.page.use_cuda
                self.assertGreaterEqual(checkbox.width(), checkbox.sizeHint().width())
                self.assertGreater(checkbox.x(), self.page.gpu_combo.x())
                option = QStyleOptionButton()
                checkbox.initStyleOption(option)
                indicator = checkbox.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, checkbox)
                checkbox.setChecked(False)
                off = checkbox.grab(indicator).toImage()
                checkbox.setChecked(True)
                on = checkbox.grab(indicator).toImage()
                self.assertFalse(on.isNull())
                self.assertNotEqual(on, off)
                self.assertEqual(indicator.size(), self.page.gpu_radio.style().subElementRect(
                    QStyle.SE_CheckBoxIndicator, option, self.page.gpu_radio).size())


if __name__ == "__main__":
    unittest.main()
