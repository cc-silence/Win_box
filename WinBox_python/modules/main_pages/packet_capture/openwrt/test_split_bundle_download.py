"""Two download actions, worker ownership, theme and scale without network."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from pathlib import Path
from threading import Event
import time
import unittest
from unittest.mock import patch, Mock
from PySide6.QtCore import QObject, Signal, QThread
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QTextEdit
from modules.ui_scale_manager import UiScaleManager
from modules.test_ui_scaling import test_application
from modules.capture_services.task_completion import start_capture_task
from modules.main_pages.packet_capture.openwrt.common_bundle_controls import CommonBundleControls

class Owner(QObject):
    activityChanged=Signal()
    settingsMessageGenerated=Signal(str,str)
    def __init__(self):
        super().__init__();self._shutting_down=False;self._openwrt_workers={}
    @property
    def is_busy(self):return bool(self._openwrt_workers)
    def _start_openwrt_worker(self,*args):start_capture_task(self,*args)
    def _cleanup_openwrt_worker(self,key):
        self._openwrt_workers.pop(key);self.activityChanged.emit()
    def _on_openwrt_worker_failed(self,*args):raise AssertionError(args)

class SplitDownloadUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=test_application()
    def setUp(self):
        self.owner=Owner();self.widgets=[];self.controls=[]
    def tearDown(self):
        for kind in ("common","capture"):
            service=getattr(self.owner,kind+"_bundle_download",None)
            if service is not None:service.cancel()
        self.wait_idle()
        for c in self.controls:c.dispose()
        for w in self.widgets:w.close();w.deleteLater()
        self.owner.deleteLater();self.app.processEvents()
    def card(self,kind,scale=100,light=False):
        widget=QWidget();widget.setProperty("lightTheme",light);UiScaleManager(scale).publish(widget)
        layout=QVBoxLayout(widget);c=CommonBundleControls(widget,layout,self.owner,kind)
        c.set_light_theme(light);self.widgets.append(widget);self.controls.append(c)
        return widget,c
    def wait_idle(self):
        deadline=time.monotonic()+5
        while self.owner.is_busy and time.monotonic()<deadline:
            self.app.processEvents();time.sleep(.002)
        self.assertFalse(self.owner.is_busy)
    def test_two_distinct_labels_and_no_service_or_disk_work_until_click(self):
        _,a=self.card("common");_,b=self.card("capture")
        self.assertEqual(a.button.text(),"\u4e0b\u8f7d\u5e38\u7528\u4f9d\u8d56\u5305")
        self.assertEqual(b.button.text(),"\u4e0b\u8f7d\u6293\u5305\u4f9d\u8d56\u5305")
        self.assertIsNone(a.service);self.assertIsNone(b.service)
        self.assertTrue(a.button.isEnabled());self.assertTrue(b.button.isEnabled())
        self.assertFalse(hasattr(self.owner,"common_bundle_download"))
        self.assertFalse(hasattr(self.owner,"capture_bundle_download"))

    def offer(self,kind):
        size=73347702 if kind=="common" else 124807447
        return dict(manifest=("signed-"+kind).encode(),payload=dict(size=size,unpacked_size=size+1000000,releases=["23.05.6","24.10.8","25.12.6"]))

    def test_click_only_inspects_size_until_user_confirms_correct_bundle(self):
        _,a=self.card("common");_,b=self.card("capture");seen=[]
        def inspect(cancel,progress,stage,**kwargs):
            seen.append(("inspect",kwargs["kind"],QThread.currentThread()!=self.app.thread()))
            return self.offer(kwargs["kind"])
        def download(cancel,progress,stage,**kwargs):
            seen.append(("download",kwargs["kind"],QThread.currentThread()!=self.app.thread()))
            self.assertEqual(kwargs["manifest"],self.offer(kwargs["kind"])["manifest"])
            progress(dict(total=10,completed=10));return {}
        with patch("modules.capture_services.openwrt.common_bundle_download.inspect_bundle",side_effect=inspect),patch("modules.capture_services.openwrt.common_bundle_download.download_bundle",side_effect=download) as download_mock:
            for c,kind,size in [(a,"common","73.35 MB"),(b,"capture","124.81 MB")]:
                c.button.click();self.wait_idle()
                self.assertIsNotNone(c.confirmation);self.assertIsNone(c.dialog)
                text="".join(w.toPlainText() for w in c.confirmation.findChildren(QTextEdit))
                self.assertIn(size,text);self.assertIn("OpenWrt 23.05 / 24.10 / 25.12",text)
                self.assertEqual(download_mock.call_count,0 if kind=="common" else 1)
                c.confirmation.yes_button.click();self.wait_idle()
                self.assertTrue(a.button.isEnabled());self.assertTrue(b.button.isEnabled())
        self.assertEqual(seen,[("inspect","common",True),("download","common",True),("inspect","capture",True),("download","capture",True)])

    def test_cancel_confirmation_does_not_download_or_keep_approval(self):
        _,c=self.card("common")
        with patch("modules.capture_services.openwrt.common_bundle_download.inspect_bundle",return_value=self.offer("common")),patch("modules.capture_services.openwrt.common_bundle_download.download_bundle") as download:
            c.button.click();self.wait_idle();c.confirmation.no_button.click()
            self.assertIsNone(c.confirmation);self.assertIsNone(c.service.offer)
            self.assertEqual(c.service.phase,"idle");download.assert_not_called()
            c.button.click();self.wait_idle()
            self.assertIsNotNone(c.confirmation);download.assert_not_called()

    def test_failed_size_check_never_downloads_and_recovers_button(self):
        _,c=self.card("capture")
        with patch("modules.capture_services.openwrt.common_bundle_download.inspect_bundle",side_effect=ValueError("bad signature")),patch("modules.capture_services.openwrt.common_bundle_download.download_bundle") as download:
            c.button.click();self.wait_idle();download.assert_not_called()
        self.assertIsNone(c.confirmation);self.assertTrue(c.button.isEnabled())
        self.assertIn("bad signature",c.status_label.text())
        self.assertIn("\u5728\u7ebf\u5b89\u88c5",c.label.text())

    def test_dispose_preserves_confirmed_download_and_rebuild_can_cancel(self):
        widget,c=self.card("capture");widget.show();started=Event()
        def download(cancel,progress,stage,**kwargs):
            started.set()
            if not cancel.wait(3):raise RuntimeError("Cancellation missing")
            raise InterruptedError("cancelled")
        with patch("modules.capture_services.openwrt.common_bundle_download.inspect_bundle",return_value=self.offer("capture")),patch("modules.capture_services.openwrt.common_bundle_download.download_bundle",side_effect=download):
            c.button.click();self.wait_idle();c.confirmation.yes_button.click()
            self.assertTrue(started.wait(1));service=c.service
            self.assertIsNotNone(c.dialog)
            self.assertIn("124.81 MB",c.dialog.path_label.text())
            c._progress(dict(completed=3000000,total=124807447,speed=1500000))
            self.assertIn("1.50 MB/s",c.dialog.message.text())
            c._progress(dict(completed=3100000,total=124807447,speed=128000))
            self.assertIn("128.0 KB/s",c.dialog.message.text())
            c.dispose();self.controls.remove(c)
            self.assertTrue(service.active);self.assertFalse(service.cancel_event.is_set())
            _,new=self.card("capture");self.assertIs(new.service,service)
            new.service.cancel();self.wait_idle();self.assertFalse(service.active)

    def test_dispose_pending_confirmation_does_not_start_download(self):
        _,c=self.card("common")
        with patch("modules.capture_services.openwrt.common_bundle_download.inspect_bundle",return_value=self.offer("common")),patch("modules.capture_services.openwrt.common_bundle_download.download_bundle") as download:
            c.button.click();self.wait_idle();self.assertIsNotNone(c.confirmation)
            c.dispose();self.controls.remove(c);download.assert_not_called()
            self.assertIsNone(c.service.offer)

    def test_size_check_cancelled_with_disposed_page_has_no_late_confirmation(self):
        _,c=self.card("capture");started=Event()
        def inspect(cancel,*args,**kwargs):
            started.set();cancel.wait(2);return self.offer("capture")
        with patch("modules.capture_services.openwrt.common_bundle_download.inspect_bundle",side_effect=inspect):
            c.button.click();self.assertTrue(started.wait(1))
            c.dispose();self.controls.remove(c);self.wait_idle()
        self.assertIsNone(c.confirmation);self.assertIsNone(c.service.offer)

    def test_button_text_fits_both_themes_and_all_supported_scales(self):
        for scale in (100,125,150,175):
            for light in (False,True):
                for kind in ("common","capture"):
                    with self.subTest(scale=scale,light=light,kind=kind):
                        widget,c=self.card(kind,scale,light);widget.resize(600,150);widget.show()
                        self.app.processEvents()
                        width=c.button.fontMetrics().horizontalAdvance(c.button.text())
                        self.assertGreaterEqual(c.button.contentsRect().width(),width)
                        self.assertGreaterEqual(c.button.height(),c.button.fontMetrics().height())
                        self.assertLess(c.button.geometry().right(),c.label.geometry().left())
                        widget.hide()

class DependencyFoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=test_application()

    def test_actual_dependency_groups_use_independent_shared_sections(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from modules.capture_services.test_dependency_groups import Owner as DependencyOwner
        from modules.common_widgets.collapsible_section import CollapsibleSection
        from modules.main_pages.packet_capture.openwrt.dependency_section import DependencySection
        from modules.main_pages.packet_capture.openwrt.common_tool_section import CommonToolSection
        from modules.dialog_theme import collapsible_section_stylesheet
        owner=DependencyOwner();root=QWidget();layout=QVBoxLayout(root)
        capture=DependencySection(root,{},lambda _:None,owner.dependency_service,owner=owner)
        common=CommonToolSection(root,owner)
        layout.addWidget(capture.card);layout.addWidget(common.card);layout.addStretch()
        try:
            self.assertIsInstance(capture.card,CollapsibleSection);self.assertIsInstance(common.card,CollapsibleSection)
            self.assertIsNot(capture.card,common.card)
            saved=capture.enabled_features()
            for light in (False,True):
                for level in (100,125,150,175):
                    scale=UiScaleManager(level);scale.publish(root);scale.apply_bound_metrics(root)
                    root.setStyleSheet(scale.scale_stylesheet(collapsible_section_stylesheet(light)))
                    capture.card.set_expanded(False,animate=False);common.card.set_expanded(False,animate=False)
                    root.resize(640,230);root.show();self.app.processEvents()
                    for section in (capture.card,common.card):
                        self.assertTrue(section.content_frame.isHidden())
                        self.assertGreaterEqual(section.title_label.width(),section.title_label.fontMetrics().horizontalAdvance(section.title_label.text()))
                        self.assertEqual(section.arrow_label.width(),scale.px(12))
                    QTest.mouseClick(capture.card.header_button,Qt.LeftButton)
                    self.assertTrue(capture.card.header_button.isChecked())
                    self.assertFalse(common.card.header_button.isChecked())
                    capture.card.set_expanded(True,animate=False)
                    common.card.set_expanded(True,animate=False)
                    capture.card.set_expanded(False,animate=False)
                    self.assertTrue(capture.card.content_frame.isHidden())
                    self.assertFalse(common.card.content_frame.isHidden())
                    self.assertEqual(capture.enabled_features(),saved)
        finally:
            common.dispose();capture.dispose();root.close();root.deleteLater();owner.deleteLater();self.app.processEvents()
