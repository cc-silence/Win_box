"""仅隐藏 PMKID 界面的离屏回归，不连接路由器。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from PySide6.QtCore import QObject,Signal,Qt
from PySide6.QtWidgets import QApplication,QWidget,QVBoxLayout,QLabel,QAbstractButton
from PySide6.QtTest import QTest
from .openwrt.models import OpenWrtSessionSnapshot
from modules.main_pages.packet_capture.openwrt.capture_tool_panel import CaptureToolPanel
from modules.main_pages.packet_capture.openwrt.capture_settings_page import CaptureSettingsPage
from modules.main_pages.packet_capture.openwrt.dependency_section import DependencySection
from modules.main_pages.packet_capture.openwrt.compatible_tool_section import CompatibleToolSection


class Service(QObject):
    openwrtSnapshotChanged=Signal(object)
    activityChanged=Signal()
    completed=Signal(str,object)
    failed=Signal(str,str)
    def __init__(self):
        super().__init__()
        self.owner=self
        self.is_busy=False
        self.openwrt_snapshot=OpenWrtSessionSnapshot()
        self.manager=NS(ssh=NS(connected=False))
        self.tools=NS(backend=NS(pmkid_capture=NS(tool_selection=None)))
    def verified_history_snapshot(self):return ()


class PmkidUiVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.service=Service()
        self.parent=QWidget();self.layout=QVBoxLayout(self.parent)
        self.preview=patch.object(CaptureSettingsPage,"_refresh_dictionary_count")
        self.preview.start();self.addCleanup(self.preview.stop)
    def tearDown(self):
        for page in self.parent.findChildren(CaptureSettingsPage):page.cancel_preview()
        self.parent.close();self.parent.deleteLater();self.service.deleteLater();self.app.processEvents()

    def test_tool_panel_refresh_keeps_pmkid_hidden_and_other_actions_work(self):
        panel=CaptureToolPanel({"mode":"filter"},self.parent);self.layout.addWidget(panel)
        self.parent.show();self.app.processEvents()
        actions=[];panel.actionRequested.connect(actions.append)
        for connected,busy,task in [(False,False,""),(True,False,""),(True,True,"handshake"),(True,False,"")]:
            panel.set_action_availability(connected,busy,{key:True for key in ("scan","handshake","pmkid","wps","password")},task)
            self.assertFalse(panel.pmkid_group.isVisible())
            self.assertFalse(panel.mode_combo.isVisible())
            self.assertFalse(panel.pmkid_button.isVisible())
        for button,action in [(panel.scan_button,"scan"),(panel.handshake_button,"handshake"),(panel.wps_button,"wps"),(panel.password_button,"password")]:
            self.assertTrue(button.isVisible());self.assertTrue(button.isEnabled())
            QTest.mouseClick(button,Qt.LeftButton)
            self.assertEqual(actions[-1],action)
        self.assertEqual(panel.collect_settings()["mode"],"filter")

    def test_dependency_row_hidden_but_saved_feature_preserved(self):
        for saved in (False,True):
            section=DependencySection(self.parent,{"enabled_features":{"pmkid":saved}},lambda action:None)
            self.layout.addWidget(section.card);self.parent.show();self.app.processEvents()
            section.set_connected(True);section.apply_snapshot(self.service.openwrt_snapshot)
            self.assertFalse(section.checks["pmkid"].isVisible())
            self.assertFalse(section.statuses["pmkid"].isVisible())
            self.assertEqual(section.enabled_features()["pmkid"],saved)
            for key in ("scan","handshake","wps","password"):
                self.assertTrue(section.checks[key].isVisible())
            self.assertTrue(section.install_button.isVisible())
            section.card.hide()

    def test_settings_preserve_hidden_values_and_shared_options(self):
        values={"pmkid_duration_seconds":600,"pmkid_idle_timeout_seconds":45,"pmkid_active_beacon":True,"active_deauth":False}
        page=CaptureSettingsPage(self.service,values,self.parent);self.layout.addWidget(page)
        self.parent.show();self.app.processEvents()
        page.apply_snapshot(self.service.openwrt_snapshot)
        self.assertFalse(page.pmkid_card.isVisible())
        for key,value in values.items():self.assertEqual(page.collect_settings()[key],value)
        self.assertTrue(page.active_deauth.isVisible());self.assertTrue(page.keep_raw.isVisible())
        for widget in page.findChildren(QWidget):
            if widget.isVisible():
                self.assertNotIn("PMKID",widget.toolTip())
                if isinstance(widget,(QLabel,QAbstractButton)):self.assertNotIn("PMKID",widget.text())

    def test_compatible_card_stays_hidden_after_snapshot(self):
        section=CompatibleToolSection(self.parent,self.service);self.layout.addWidget(section.card)
        self.parent.show();self.app.processEvents();section.apply_snapshot(None)
        self.assertFalse(section.card.isVisible())
        self.assertFalse(section.check_button.isVisible())
        section.dispose()

    def test_two_themes_four_scales_keep_hidden_groups_collapsed(self):
        from modules.main_pages.base_page_styles import inject_font_points,font_family
        panel=CaptureToolPanel({},self.parent);self.layout.addWidget(panel)
        section=DependencySection(self.parent,{},lambda action:None);self.layout.addWidget(section.card)
        for theme in ("light","dark"):
            source=Path(__file__).resolve().parents[2]/"themes/page_partials"/("packet_capture_"+theme+".qss")
            for scale in (1,1.25,1.5,1.75):
                qss=inject_font_points(source.read_text(encoding="utf-8"),12*scale,10*scale,9*scale,None).replace("__FONT_FAMILY__",font_family(None))
                self.parent.setStyleSheet(qss);self.parent.resize(int(720*scale),int(900*scale))
                self.parent.show();self.app.processEvents()
                self.assertFalse(panel.pmkid_group.isVisible())
                self.assertFalse(section.pmkid_row.isVisible())
                self.assertTrue(panel.handshake_button.isVisible())
                self.assertFalse(self.parent.grab().isNull())


if __name__=="__main__":unittest.main()
