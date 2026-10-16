"""活动行实际绘制和逐目标结果回写的离线回归。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock
from PySide6.QtCore import Qt,QPoint
from PySide6.QtGui import QImage,QPainter
from PySide6.QtWidgets import QWidget,QVBoxLayout,QStyle,QStyleOptionViewItem
from modules.test_capture_scale_controls import CaptureControlScaleTests
from modules.main_pages.packet_capture.openwrt.access_point_table import AccessPointTable
from modules.capture_services.test_result_policy import ResultStateTests
from modules.capture_services.test_handshake_batch_contract import saved
from modules.capture_services.test_auto_handshake import point
from modules.capture_services.backends.openwrt_backend import HandshakeBatchResult
from modules.capture_services.openwrt.models import AccessPointCaptureState,OpenWrtConnectionState
from modules.capture_services.auto_handshake import AutoHandshakeRequest,AutoScanPlan
from modules.capture_services.auto_handshake_service import AutoHandshakeResult


class LiveResultTests(unittest.TestCase):
    setUpClass=classmethod(ResultStateTests.setUpClass.__func__)
    setUp=ResultStateTests.setUp
    tearDown=ResultStateTests.tearDown

    def test_result_visible_before_batch_end_and_not_duplicated(self):
        entry=saved()
        self.service.openwrt_backend.snapshot=replace(self.service.openwrt_snapshot,
            access_points=(entry.target,point(2)),capturing_bssids=(entry.target.bssid,))
        self.service.task_controller.begin("handshake","s")
        self.service._on_openwrt_handshakes_progress(entry)
        current=self.service.openwrt_snapshot
        self.assertEqual(current.access_points[0].capture_state,AccessPointCaptureState.CAPTURED)
        self.assertFalse(current.capturing_bssids)
        self.assertTrue(current.artifacts[0].verified)
        self.assertTrue(self.service.task_controller.busy)
        self.service._merge_openwrt_handshake_results(HandshakeBatchResult(False,(entry,)))
        self.assertEqual(len(self.service.openwrt_snapshot.artifacts),len(current.artifacts))

    def test_start_operation_connects_structured_target_callback(self):
        self.service.openwrt_backend.snapshot=replace(self.service.openwrt_snapshot,
            connection_state=OpenWrtConnectionState.CONNECTED,access_points=(point(),point(2)))
        self.service._start_openwrt_worker=Mock()
        self.service.openwrt_backend.capture_handshakes_passive=Mock()
        self.assertTrue(self.service.capture_openwrt_handshakes_async({},(point().bssid,point(2).bssid)))
        operation=self.service._start_openwrt_worker.call_args.args[1]
        progress=Mock()
        operation(Event(),progress,Mock())
        self.assertIs(self.service.openwrt_backend.capture_handshakes_passive.call_args.kwargs["target_callback"],progress)

    def test_idle_block_reports_unstarted_authorized_targets(self):
        owner=self.service;owner.task_controller.begin("auto_handshake","auto")
        auto=owner.auto_handshake;auto._session_id="auto";auto._event=Event()
        auto._request=AutoHandshakeRequest.from_selection((point(),point(2)),{})
        self.messages.clear()
        auto._finished(AutoHandshakeResult(AutoScanPlan("idle_radio_unavailable",detail="当前没有空闲射频。"),None))
        text,level=self.messages[-1]
        self.assertIn("未开始",text);self.assertIn("尚未处理 2 个",text)
        self.assertNotIn("符合 0 个",text);self.assertEqual(level,"warning")


    def test_embedded_toolbar_buttons_fit_viewport_with_right_clearance(self):
        from modules.main_pages.packet_capture.openwrt.openwrt_page import OpenWrtCapturePage
        from modules.ui_scale_manager import UiScaleManager
        from PySide6.QtWidgets import QPushButton
        page=OpenWrtCapturePage(self.service,{})
        f=CaptureControlScaleTests();f.setUpClass()
        UiScaleManager().register_layout_tree(page)
        page.resize(1250,430);page.show()
        try:
            for light in (False,True):
                for scale in (100,125,150,175):
                    f.apply(page,scale,light);f.app.processEvents()
                    area=page.tools_scroll
                    end=area.mapTo(page,QPoint()).x()+area.width()
                    self.assertGreaterEqual(page.width()-end,UiScaleManager(scale).px(4))
                    for button in page.tools.findChildren(QPushButton):
                        if button.isVisible():
                            right=button.mapTo(area.viewport(),QPoint()).x()+button.width()
                            self.assertLessEqual(right,area.viewport().width())
        finally:
            self.service.openwrtSnapshotChanged.disconnect(page.apply_snapshot)
            page.close();page.deleteLater()


class ActiveCheckboxPaintTests(unittest.TestCase):
    def test_green_row_retains_indicator_in_both_themes_and_four_scales(self):
        f=CaptureControlScaleTests();f.setUpClass()
        root=QWidget();layout=QVBoxLayout(root);table=AccessPointTable(root)
        layout.addWidget(table);table.set_access_points((replace(point(),selected=True),))
        root.resize(1100,250);root.show()
        try:
            for light in (False,True):
                for scale in (100,125,150,175):
                    f.apply(root,scale,light);table.set_light_theme(light);f.app.processEvents()
                    index=table.model().index(0,table.STATUS_COLUMN)
                    def paint(active):
                        table.set_capturing_bssids((point().bssid,) if active else ())
                        option=QStyleOptionViewItem();table.initViewItemOption(option);option.widget=table
                        option.rect=table.visualRect(index);option.rect.moveTopLeft(QPoint())
                        option.state|=QStyle.State_Selected
                        image=QImage(option.rect.size(),QImage.Format_ARGB32);image.fill(Qt.transparent)
                        painter=QPainter(image);table.itemDelegate().paint(painter,option,index);painter.end()
                        return image
                    before,after=paint(False),paint(True)
                    color="#8fc5ee" if light else "#4a8db7"
                    def colored(image):
                        return {(x,y) for x in range(image.width()) for y in range(image.height())
                                if image.pixelColor(x,y).name()==color}
                    self.assertTrue(colored(before),(light,scale))
                    self.assertEqual(colored(before),colored(after),(light,scale))
                    self.assertEqual(after.pixelColor(2,2),table._capturing_bg())
        finally:root.close();root.deleteLater()
