"""导出按钮与后台保存的离屏验证。"""
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Signal, QThreadPool
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from modules.capture_services.openwrt.models import OpenWrtSessionSnapshot
from modules.capture_services.test_signal_list_export import points
from modules.ui_scale_manager import UiScaleManager
from ..capture_page_styles import CapturePageStyleManager
from .openwrt_page import OpenWrtCapturePage


class Service(QObject):
    openwrtSnapshotChanged = Signal(object)
    def __init__(self):
        super().__init__()
        self.openwrt_snapshot = OpenWrtSessionSnapshot(access_points=points())
        self.clear_verified_result = Mock()
        self.set_openwrt_selected_bssids = Mock()


class ExportUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Service()
        self.info = SimpleNamespace(append_info=Mock(),set_local_masker=Mock())
        self.page = OpenWrtCapturePage(self.service, {}, None)
        self.page.info_panel = self.info
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.signal_export.dispose)

    def wait(self):
        deadline=time.monotonic()+5
        while self.page.signal_export._job is not None and time.monotonic()<deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertIsNone(self.page.signal_export._job)

    def test_click_exports_all_snapshot_without_remote_action(self):
        forwarded=Mock(); self.page.actionRequested.connect(forwarded)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'list.txt'
            with patch('.'.join([__package__,'signal_list_export.QFileDialog.getSaveFileName']),return_value=(str(path),'TXT (*.txt)')):
                self.page.tools.export_signals_button.click()
                self.assertFalse(self.page.tools.export_signals_button.isEnabled())
                self.page.signal_export.export()
                self.service.openwrt_snapshot=replace(self.service.openwrt_snapshot,access_points=())
                self.page.apply_snapshot(self.service.openwrt_snapshot)
                self.wait()
            self.assertTrue(path.is_file())
            self.assertEqual(len(path.read_text(encoding='utf-8-sig').splitlines()),5)
            self.assertFalse(self.page.tools.export_signals_button.isEnabled())
            self.info.append_info.assert_called_once()
            forwarded.assert_not_called()
            self.service.set_openwrt_selected_bssids.assert_not_called()
        self.page.tools.scan_button.click()
        forwarded.assert_called_once_with('scan')

    def test_save_dialog_cancel_does_not_start_job(self):
        with patch('.'.join([__package__,'signal_list_export.QFileDialog.getSaveFileName']),return_value=('','')):
            self.page.tools.export_signals_button.click()
        self.assertIsNone(self.page.signal_export._job)
        self.assertTrue(self.page.tools.export_signals_button.isEnabled())

    def test_dispose_cancels_without_late_page_callbacks(self):
        entered=Event(); release=Event(); seen=[]
        def controlled(points,path,cancel):
            entered.set(); release.wait(3); seen.append(cancel.is_set()); raise InterruptedError()
        with tempfile.TemporaryDirectory() as tmp, patch(
            'modules.capture_services.signal_list_export.export_signal_list',side_effect=controlled
        ),patch('.'.join([__package__,'signal_list_export.QFileDialog.getSaveFileName']),return_value=(str(Path(tmp)/'list.txt'),'TXT (*.txt)')):
            self.page.tools.export_signals_button.click()
            self.assertTrue(entered.wait(2))
            self.page.signal_export.dispose(); release.set()
            self.assertTrue(QThreadPool.globalInstance().waitForDone(3000))
            self.app.processEvents()
            self.assertEqual(seen,[True])
            self.info.append_info.assert_not_called()

    def test_export_button_theme_and_scale_geometry(self):
        for light in (False,True):
            for level in (100,125,150,175):
                with self.subTest(light=light,level=level):
                    manager=UiScaleManager(level)
                    self.page.scale_manager=manager
                    manager.publish(self.page)
                    sheet=CapturePageStyleManager(SimpleNamespace(scale_manager=manager))._capture_stylesheet(light)
                    self.page.setStyleSheet(sheet)
                    self.page.resize(manager.px(900),manager.px(650))
                    self.page.ensurePolished();self.page.layout().activate()
                    self.page.tools.layout().activate();self.app.processEvents()
                    button=self.page.tools.export_signals_button
                    self.assertGreaterEqual(button.width(),button.fontMetrics().horizontalAdvance(button.text())+8)
                    self.assertLessEqual(button.geometry().right(),button.parentWidget().width())
                    self.assertEqual(button.objectName(),self.page.tools.scan_button.objectName())
