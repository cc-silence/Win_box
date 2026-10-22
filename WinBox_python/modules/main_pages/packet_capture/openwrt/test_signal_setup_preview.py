"""无线设置首版的定向离屏验收；不连接设备、不执行无线命令。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QLineEdit
from modules.capture_services.openwrt.models import AccessPointInfo, OpenWrtRadioInfo
from modules.capture_services.openwrt.signal_models import RouterSignal, SignalInventory, SignalSnapshot
from modules.capture_services.test_signal_install_button import _StubService
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.common_widgets.resizable_list_panel import ResizableListPanel
from modules.common_widgets.spaced_item_delegate import SpacedItemDelegate
from modules.main_pages.packet_capture.openwrt.router_signal_page import RouterSignalPage
from modules.main_pages.packet_capture.openwrt.signal_setup_dialogs import AccessPointSetupDialog, RelayPasswordDialog, RelaySetupDialog
from modules.main_pages.packet_capture.openwrt.signal_setup_panels import radio_choices
from modules.ui_scale_manager import UiScaleManager


class SignalSetupTests(unittest.TestCase):
    """验证可审阅界面、真实执行隔离、窗口回收与原有行状态。"""
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from PySide6.QtGui import QFontDatabase, QFont
        from pathlib import Path
        if not QFontDatabase.families():
            font_file = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
            if font_file.exists():
                QFontDatabase.addApplicationFont(str(font_file))
        cls.app.setFont(QFont("Microsoft YaHei", 10))

    def setUp(self):
        self.service = _StubService()
        self.service.set_details_enabled = Mock()
        self.row = RouterSignal("home", "Home", "ap", "radio7", "5g", False, False, "active")
        self.service.snapshot = SignalSnapshot(SignalInventory((self.row,), "test"), connected=True, stale=False)
        self.page = RouterSignalPage(self.service, None)
        self.page.resize(1000, 700)

    def tearDown(self):
        self.page.dispose()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_three_sections_reuse_common_table_parts(self):
        panel = self.page.setup_panels
        self.assertEqual(self.page.configured_section.title, "已配置信号")
        self.assertEqual(panel.transmit_section.title, "发射信号")
        self.assertEqual(panel.relay_section.title, "无线中继")
        self.assertIsInstance(panel.table_panel, ResizableListPanel)
        self.assertIsInstance(panel.table.itemDelegate(), SpacedItemDelegate)
        self.assertIsInstance(panel.table.verticalScrollBar(), AutoHideScrollBar)
        self.assertFalse(panel.scan_button.isEnabled())
        self.assertEqual(panel.table.rowCount(), 0)

    def test_radio_names_do_not_imply_band_and_devices_without_signals_remain_visible(self):
        device = (OpenWrtRadioInfo("radio9", bands=("2.4G",)), OpenWrtRadioInfo("radio0"))
        choices = dict(radio_choices(device, ()))
        self.assertEqual(choices["radio9"], "2.4G")
        self.assertEqual(choices["radio0"], "未知频段")
        mismatch = replace(self.row, radio="radio9")
        self.assertEqual(dict(radio_choices(device, (mismatch,)))["radio9"], "未知频段")

    def test_same_band_buttons_are_distinct_and_reused(self):
        second = replace(self.row, section="second", radio="radio8")
        self.service.snapshot = replace(self.service.snapshot, inventory=SignalInventory((self.row, second), "test"))
        self.page.apply_snapshot(self.service.snapshot)
        panel = self.page.setup_panels
        first_button = panel.radio_buttons["radio7"]
        self.assertIn("radio7", first_button.text())
        self.assertIn("radio8", panel.radio_buttons["radio8"].text())
        self.page.apply_snapshot(self.service.snapshot)
        self.assertIs(panel.radio_buttons["radio7"], first_button)

    def test_row_edit_uses_latest_model_and_respects_task_state(self):
        widget = self.page._row_widgets["home"]
        changed = replace(self.row, ssid="Latest")
        self.service.snapshot = replace(self.service.snapshot, inventory=SignalInventory((changed,), "new"))
        self.page.apply_snapshot(self.service.snapshot)
        with patch.object(self.page.setup_panels, "edit") as edit:
            widget.edit_button.click()
            edit.assert_called_once_with(changed)
        self.page.apply_snapshot(replace(self.service.snapshot, busy=True))
        self.assertFalse(widget.edit_button.isEnabled())
        self.assertFalse(widget.button.isEnabled())

    def test_ap_default_is_simple_and_advanced_navigation_works(self):
        dialog = AccessPointSetupDialog("radio7", "5G", self.page)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.name_edit.isVisible())
        self.assertTrue(dialog.password.isVisible())
        self.assertTrue(dialog.common_section.content_frame.isHidden())
        self.assertTrue(dialog.advanced_section.content_frame.isHidden())
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertTrue(callable(dialog.width))
        dialog.common_section.set_expanded(True, animate=False)
        dialog.common_tabs.buttons[1].click()
        self.assertEqual(dialog.common_tabs.stack.currentIndex(), 1)
        dialog.password.edit.setText("secret-value")
        self.assertEqual(dialog.password.edit.echoMode(), QLineEdit.Password)
        dialog.password.toggle.click()
        self.assertEqual(dialog.password.edit.echoMode(), QLineEdit.Normal)
        self.assertFalse(dialog.password.toggle.icon().isNull())
        dialog.reject()
        self.assertEqual(dialog.password.edit.text(), "")
        dialog.deleteLater()

    def test_ap_edit_shares_window_and_does_not_read_original_password(self):
        dialog = AccessPointSetupDialog("radio7", "5G", self.page, row=self.row)
        self.assertTrue(dialog.editing)
        self.assertEqual(dialog.name_edit.text(), "Home")
        self.assertEqual(dialog.password.edit.text(), "")
        self.assertFalse(dialog.save_button.isEnabled())
        dialog.reject()
        dialog.deleteLater()

    def test_password_step_never_implies_verification_success(self):
        dialog = RelayPasswordDialog("Target", self.page)
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertEqual(dialog.save_button.text(), "验证连接")
        self.assertIn("预览", dialog.preview_button.text())
        dialog.reject()
        dialog.deleteLater()
        target = AccessPointInfo("02:00:00:00:00:01", "Target")
        self.page.setup_panels.join_network(target)
        password_step = next(iter(self.page.setup_panels._dialogs))
        password_step.password.edit.setText("private-password")
        password_step.preview_button.click()
        details = next(iter(self.page.setup_panels._dialogs))
        self.assertIsInstance(details, RelaySetupDialog)
        self.assertIn("尚未验证", details.connection_label.text())
        self.assertEqual(details.password.edit.text(), "private-password")
        self.assertEqual(password_step.password.edit.text(), "")
        details.reject()
        self.assertEqual(details.password.edit.text(), "")
        self.assertFalse(self.page.setup_panels._dialogs)

    def test_relay_default_hides_password_and_cancel_does_not_keep_draft(self):
        dialog = RelaySetupDialog("Target", self.page, password="memory-only")
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.name_edit.text(), "Target")
        self.assertEqual(dialog.target_label.text(), "Target")
        self.assertTrue(dialog.other_section.content_frame.isHidden())
        self.assertFalse(dialog.password.isVisible())
        dialog.other_section.set_expanded(True, animate=False)
        dialog.other_tabs.buttons[1].click()
        dialog.protocol.setCurrentIndex(dialog.protocol.findData("static"))
        self.assertTrue(dialog.address.isEnabled())
        dialog.reject()
        self.assertEqual(dialog.password.edit.text(), "")
        reopened = RelaySetupDialog("Target", self.page)
        self.assertEqual(reopened.password.edit.text(), "")
        reopened.reject()
        dialog.deleteLater()
        reopened.deleteLater()

    def test_disconnect_clears_dialogs_and_removes_old_device_buttons(self):
        self.page.setup_panels.add_access_point("radio7", "5G")
        dialog = next(iter(self.page.setup_panels._dialogs))
        dialog.password.edit.setText("private")
        self.service.snapshot = SignalSnapshot()
        self.page.apply_snapshot(self.service.snapshot)
        self.assertFalse(self.page.setup_panels._dialogs)
        self.assertFalse(self.page.setup_panels.radio_buttons)
        self.assertEqual(dialog.password.edit.text(), "")

    def test_real_page_rejects_example_results(self):
        with self.assertRaises(ValueError):
            self.page.setup_panels.show_preview_networks((AccessPointInfo("02:00:00:00:00:01"),))

    def test_edit_does_not_start_remote_tasks(self):
        self.service.change = Mock()
        self.service.refresh = Mock()
        self.page._request_edit(self.row)
        self.service.change.assert_not_called()
        self.service.refresh.assert_not_called()
        self.assertEqual(len(self.page.setup_panels._dialogs), 1)

    def test_narrow_dialog_buttons_remain_accessible_at_four_scales(self):
        for scale in (100, 125, 150, 175):
            self.page.setProperty("winboxUiScale", scale)
            dialog = AccessPointSetupDialog("radio7", "5G", self.page)
            dialog.show()
            self.app.processEvents()
            self.assertGreater(dialog.width(), 0)
            self.assertTrue(dialog.cancel_button.isVisible())
            self.assertGreater(dialog.scroll_area.viewport().height(), 0)
            for section in (dialog.common_section, dialog.advanced_section):
                section.set_expanded(True, animate=False)
            self.app.processEvents()
            self.assertTrue(dialog.common_tabs.isVisible())
            self.assertTrue(dialog.advanced_tabs.isVisible())
            self.assertTrue(dialog.window_frame.rect().contains(dialog.cancel_button.mapTo(dialog.window_frame, dialog.cancel_button.rect().center())))
            dialog.reject()
            dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
