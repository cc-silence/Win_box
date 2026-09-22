"""自动抓包按钮到真实服务/worker 的离屏回归，不连接真实网络。"""

import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from modules.capture_services import test_auto_handshake_service as fixtures
from modules.capture_services.test_auto_handshake import point
from modules.capture_services.parallel_handshake import ParallelProgress
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.main_pages.packet_capture_page import PacketCapturePage

ACTION = "modules.main_pages.packet_capture.openwrt.auto_handshake_action"


class AutoUiTests(unittest.TestCase):
    """复用隔离设备夹具，实际创建完整抓包页面并走 actionRequested 启停链。"""

    setUpClass = classmethod(fixtures.AutoServiceTests.setUpClass.__func__)
    scan = fixtures.AutoServiceTests.scan
    capture = fixtures.AutoServiceTests.capture
    wait_for = fixtures.AutoServiceTests.wait_for
    finish = fixtures.AutoServiceTests.finish

    def setUp(self):
        fixtures.AutoServiceTests.setUp(self)
        self.page = None
        self.manager = CaptureSettingsManager(Path(self.tmp.name) / "settings.json")
        self.manager.save({"openwrt": self.settings})
        p = patch("modules.main_pages.packet_capture.openwrt.capture_settings_page.CaptureSettingsPage._refresh_dictionary_count")
        p.start()
        self.addCleanup(p.stop)
        self.service.load_saved_openwrt_password = Mock(return_value="")
        self.confirm = patch(ACTION + ".ConfirmDialog")
        self.dialog = self.confirm.start()
        self.addCleanup(self.confirm.stop)
        self.dialog.Accepted = 1
        self.dialog.return_value.exec.return_value = 1
        self.notice = patch(ACTION + ".MessageDialog")
        self.notice.start()
        self.addCleanup(self.notice.stop)

    def build(self, light=False, width=760):
        self.page = PacketCapturePage(self.service, settings_manager=self.manager, light_theme=light)
        self.page.resize(width, 660)
        self.page.openwrt_tab.tabs.setCurrentIndex(2)
        self.page.show()
        self.app.processEvents()
        return self.page.openwrt_tab.capture_page.tools

    def dispose_page(self):
        if self.page is not None:
            self.page.dispose()
            self.page.close()
            self.page.deleteLater()
            self.page = None
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()

    def tearDown(self):
        self.dispose_page()
        fixtures.AutoServiceTests.tearDown(self)

    def test_empty_selection_and_rejected_confirmation_do_not_start(self):
        tools = self.build()
        self.service.set_openwrt_selected_bssids(())
        QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
        self.dialog.assert_not_called()
        self.assertFalse(self.service.task_controller.busy)
        self.service.set_openwrt_selected_bssids((point().bssid,))
        self.dialog.return_value.exec.return_value = 0
        QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
        self.dialog.assert_called_once()
        self.backend.wifi_scanner.scan.assert_not_called()
        self.assertFalse(self.service.task_controller.busy)

    def test_confirmation_lists_all_authorized_and_masks_identifiers(self):
        selected = tuple(point(i, ssid=f"private-{i}") for i in range(1, 13))
        self.service.set_openwrt_access_points(selected)
        self.manager.save({"openwrt": dict(self.settings, mask_ssid_column=True, mask_bssid_column=True)})
        tools = self.build()
        # 现有配置 schema 不声明隐私字段；直接使用页面表头开关，与正常用户操作相同。
        self.page.openwrt_tab.capture_page.access_points.set_masked(True, True, notify=False)
        self.dialog.return_value.exec.return_value = 0
        QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
        text = self.dialog.call_args.args[1]
        for p in selected:
            self.assertNotIn(p.bssid, text)
            self.assertNotIn(p.ssid, text)
        self.assertIn("12.", text)
        self.assertIn("被动", text)
        self.assertIn("无空闲立即结束", text)
        self.assertNotIn("remember_option_text", self.dialog.call_args.kwargs)

    def test_button_stop_and_live_page_rebuild_both_themes(self):
        for light in (False, True):
            with self.subTest(light=light):
                self.service.set_openwrt_access_points((point(), point(2), point(3)))
                self.service.set_verified_history({point(3).bssid: {"cap_path": "completed.cap"}})
                self.gate = Event()
                tools = self.build(light)
                QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
                self.wait_for(lambda: self.service.openwrt_snapshot.auto_stage == "capturing")
                self.assertEqual(tools.auto_handshake_button.text(), "停止自动抓包")
                self.assertFalse(tools.handshake_button.isEnabled())
                self.assertFalse(tools.scan_button.isEnabled())
                self.assertTrue(tools.auto_handshake_button.property("guided"))
                self.assertFalse(self.page.openwrt_tab.capture_page.access_points.isEnabled())
                self.dispose_page()
                self.assertTrue(self.service.task_controller.busy)
                self.assertFalse(self.service.auto_handshake._event.is_set())
                tools = self.build(light)
                self.assertEqual(tools.auto_handshake_button.text(), "停止自动抓包")
                self.assertTrue(self.page.rect().contains(tools.auto_handshake_button.mapTo(self.page, tools.auto_handshake_button.rect().center())))
                self.assertFalse(self.page.grab().isNull())
                QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
                self.assertFalse(tools.auto_handshake_button.isEnabled())
                self.assertEqual(self.service.openwrt_snapshot.auto_stage, "stopping")
                self.gate.set()
                self.finish()
                self.assertEqual(tools.auto_handshake_button.text(), "开始自动抓包")
                self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "cancelled")
                self.assertFalse(tools.auto_handshake_button.property("guided"))
                self.assertIn("自动抓包", self.page.info_panel.info_box.toPlainText())
                self.dispose_page()
        self.service._notify_task_result.assert_not_called()

    def test_finished_summary_history_and_results_survive_full_rebuild(self):
        tools = self.build(True, 1100)
        QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
        self.finish()
        before = self.service.openwrt_snapshot
        self.assertEqual(before.auto_outcome, "completed")
        self.assertIn(point().bssid, self.service.verified_history_snapshot())
        self.dispose_page()
        # 模拟页面释放期间结果产生，旧文件中没有新增历史；重建不能覆盖服务内存。
        self.manager.save({"openwrt": self.settings})
        tools = self.build(False)
        self.assertEqual(self.service.openwrt_snapshot.artifacts, before.artifacts)
        self.assertIn(point().bssid, self.service.verified_history_snapshot())
        self.assertIn(before.auto_summary, self.page.info_panel.info_box.toPlainText())
        self.assertTrue(tools.open_dir_button.property("hasCaptureResult"))
        self.assertEqual(tools.auto_handshake_button.text(), "开始自动抓包")

    def test_parallel_setting_save_rebuild_cancel_and_frozen_execution_both_themes(self):
        from modules.capture_services.backends.openwrt_backend import HandshakeBatchResult

        for light in (False, True):
            self.service.set_openwrt_access_points((point(), point(2)))
            self.service.set_verified_history({})
            self.manager.save({"openwrt": dict(self.settings, auto_parallel_radios=False)})
            tools = self.build(light, 760)
            options = self.page.openwrt_tab.settings_page
            self.assertFalse(options.auto_parallel_radios.isChecked())
            options.auto_parallel_radios.setChecked(True)
            self.assertTrue(self.manager.load()["openwrt"]["auto_parallel_radios"])
            self.dispose_page()
            tools = self.build(light, 760)
            self.assertTrue(self.page.openwrt_tab.settings_page.auto_parallel_radios.isChecked())
            self.page.openwrt_tab.tabs.setCurrentIndex(3)
            self.page.openwrt_tab.settings_page.scroll_area.ensureWidgetVisible(
                self.page.openwrt_tab.settings_page.auto_parallel_radios)
            self.app.processEvents()
            self.assertFalse(self.page.grab().isNull())
            self.page.openwrt_tab.tabs.setCurrentIndex(2)
            self.dialog.return_value.exec.return_value = 0
            QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
            self.assertIn("多网卡", self.dialog.call_args.args[1])
            self.assertFalse(self.service.task_controller.busy)

            self.dialog.return_value.exec.return_value = 1
            gate = Event()

            def parallel(backend, settings, targets, event, progress, message):
                self.assertTrue(settings["auto_parallel_radios"])
                self.assertFalse(settings["active_deauth"])
                progress(ParallelProgress(2, 2, 0, 2, (("phy0", "capturing"), ("phy1", "capturing"))))
                self.assertTrue(gate.wait(3))
                return HandshakeBatchResult(event.is_set(), ())

            with patch(fixtures.AUTO + ".capture_parallel", side_effect=parallel) as parallel_call:
                QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
                self.wait_for(lambda: "2/2" in self.service.openwrt_snapshot.progress.title)
                self.page.openwrt_tab.settings_page.auto_parallel_radios.setChecked(False)
                self.dispose_page()
                tools = self.build(light, 760)
                self.assertIn("2/2", self.service.openwrt_snapshot.progress.title)
                self.assertEqual(tools.auto_handshake_button.text(), "停止自动抓包")
                QTest.mouseClick(tools.auto_handshake_button, Qt.LeftButton)
                gate.set()
                self.finish()
                parallel_call.assert_called_once()
            self.assertFalse(self.manager.load()["openwrt"]["auto_parallel_radios"])
            self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "cancelled")
            self.dispose_page()


if __name__ == "__main__":
    unittest.main()
