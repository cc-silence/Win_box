"""信号页“安装中→取消安装”按钮切换离屏回归。

只构造页面空壳并驱动 apply_snapshot，不建真实服务、不发网络命令。
"""

import os
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from modules.capture_services.openwrt.signal_models import SignalSnapshot
from modules.capture_services.openwrt.signal_models import RouterSignal, SignalInventory
from modules.capture_services.privacy_mask import MASKED_TEXT
from modules.main_pages.packet_capture.openwrt.router_signal_page import (
    RouterSignalPage,
)


class _StubService(QObject):
    snapshotChanged = Signal(object)
    reconnectRequired = Signal(str)
    messageGenerated = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.snapshot = SignalSnapshot()
        self.messages = []
        self.cancelled = False

    def refresh(self):
        return True

    def cancel(self):
        self.cancelled = True
        return True

    def active(self):
        return False


class SignalInstallCancelButtonTests(unittest.TestCase):
    """验证安装中按钮变“取消安装”、结束后恢复，点击走取消路径。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.service = _StubService()
        self.page = RouterSignalPage(self.service, None)

    def _apply(self, **kwargs):
        self.service.snapshot = SignalSnapshot(connected=True, **kwargs)
        self.page.apply_snapshot(self.service.snapshot)

    def test_idle_shows_refresh_and_hides_cancel(self):
        self._apply()
        self.assertEqual(self.page.refresh_button.text(), "刷新信号列表")
        self.assertFalse(self.page.stop_button.isHidden())

    def test_installing_shows_cancel_button(self):
        self._apply(installing=True, busy=True)
        self.assertEqual(self.page.refresh_button.text(), "取消安装")
        self.assertTrue(self.page.refresh_button.isEnabled())
        self.assertTrue(self.page.stop_button.isHidden())

    def test_click_during_installing_cancels(self):
        self._apply(installing=True, busy=True)
        self.page._on_refresh()
        self.assertTrue(self.service.cancelled)

    def test_after_install_refresh_restored(self):
        self._apply(installing=True, busy=True)
        self._apply(installing=False, busy=False)
        self.assertEqual(self.page.refresh_button.text(), "刷新信号列表")
        self.assertFalse(self.page.stop_button.isHidden())


def _demo_rows():
    return (
        RouterSignal(section="wlan_ap", ssid="MyHome", mode="ap", radio="radio0",
                     band="2g", disabled=False, radio_disabled=False, running="active"),
        RouterSignal(section="wlan_sta", ssid="UpNet", mode="sta", radio="radio1",
                     band="5g", disabled=False, radio_disabled=False, running="active"),
    )


class SignalNameMaskTests(unittest.TestCase):
    """验证名称隐藏开关真实作用于行显示；开关是纯本机显示偏好，不保存，重开默认关闭。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.service = _StubService()
        self.page = RouterSignalPage(self.service, None)

    def _apply_rows(self):
        self.service.snapshot = SignalSnapshot(
            connected=True, busy=False, stale=False,
            inventory=SignalInventory(rows=_demo_rows()),
        )
        self.page.apply_snapshot(self.service.snapshot)

    def _label_texts(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QLabel
        # 旧行控件 deleteLater 后需刷掉 DeferredDelete 事件才真正销毁，先刷掉再收集。
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        return [label.text() for label in self.page.content.findChildren(QLabel)]

    def test_default_is_unmasked(self):
        self.assertFalse(self.page.mask_names_check.isChecked())
        self._apply_rows()
        texts = self._label_texts()
        self.assertIn("MyHome", texts)
        self.assertIn("UpNet", texts)
        self.assertNotIn(MASKED_TEXT, texts)

    def test_mask_hides_all_rows(self):
        self._apply_rows()
        self.page.mask_names_check.setChecked(True)
        texts = self._label_texts()
        self.assertNotIn("MyHome", texts)
        self.assertNotIn("UpNet", texts)
        self.assertIn(MASKED_TEXT, texts)

    def test_uncheck_restores_real_names(self):
        self._apply_rows()
        self.page.mask_names_check.setChecked(True)
        self.page.mask_names_check.setChecked(False)
        texts = self._label_texts()
        self.assertIn("MyHome", texts)
        self.assertIn("UpNet", texts)

    def test_reopen_defaults_to_unmasked_without_saving(self):
        self._apply_rows()
        self.page.mask_names_check.setChecked(True)
        reopened = RouterSignalPage(self.service, None)
        try:
            self.assertFalse(reopened.mask_names_check.isChecked())
        finally:
            reopened.deleteLater()


class SignalBusyStateTests(unittest.TestCase):
    """他任务忙碌时刷新按钮改名“XX，无法使用”，结束自动恢复。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.service = _StubService()
        self.page = RouterSignalPage(self.service, None)

    def _real_service(self):
        from PySide6.QtCore import QObject, Signal
        from unittest.mock import Mock
        from modules.capture_services.router_signal_service import RouterSignalService
        from modules.capture_services.task_controller import CaptureTaskController

        class Owner(QObject):
            openwrtSnapshotChanged = Signal(object)

            def __init__(self):
                super().__init__()
                self.task_controller = CaptureTaskController(self)
                self.openwrt_backend = Mock()
                self.openwrt_backend.command_runner = Mock()

        return RouterSignalService(Owner())

    def test_busy_label_follows_task_type_and_clears_on_idle(self):
        service = self._real_service()
        service._controller_state_changed("capturing", "handshake", "s")
        self.assertEqual(service.snapshot.busy_label, "抓包中")
        self.assertIn("抓包中", service.snapshot.detail)
        service._controller_state_changed("capturing", "wifi_scan", "s")
        self.assertEqual(service.snapshot.busy_label, "信号扫描中")
        service._controller_state_changed("idle", "handshake", "s")
        self.assertEqual(service.snapshot.busy_label, "")
        self.assertTrue(service.snapshotChanged is not None)

    def test_refresh_button_shows_busy_text(self):
        self.service.snapshot = SignalSnapshot(
            connected=True, busy=True, stale=True, busy_label="抓包中",
            detail="抓包中，当前功能不可用；结束自动恢复。",
        )
        self.page.apply_snapshot(self.service.snapshot)
        self.assertEqual(self.page.refresh_button.text(), "抓包中，无法使用")
        self.assertFalse(self.page.refresh_button.isEnabled())
        self.service.snapshot = SignalSnapshot(connected=True, busy=False, stale=False)
        self.page.apply_snapshot(self.service.snapshot)
        self.assertEqual(self.page.refresh_button.text(), "刷新信号列表")
        self.assertTrue(self.page.refresh_button.isEnabled())


class SignalRepairTests(unittest.TestCase):
    """“已启用·未运行”行给“重新启用”，点后走修复不走禁用。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.service = _StubService()
        self.service.repair = Mock(return_value=True)
        self.page = RouterSignalPage(self.service, None)

    def _apply_broken(self):
        broken = RouterSignal(section="wifinet1", ssid="Home5G", mode="ap", radio="radio1",
                              band="5g", disabled=False, radio_disabled=False, running="inactive")
        self.service.snapshot = SignalSnapshot(
            connected=True, busy=False, stale=False,
            inventory=SignalInventory(rows=(broken,)),
        )
        self.page.apply_snapshot(self.service.snapshot)

    def _row_buttons(self):
        from PySide6.QtWidgets import QPushButton
        return [button for button in self.page.content.findChildren(QPushButton)
                if button.text() in ("启用", "禁用", "重新启用")]

    def test_broken_row_offers_repair_not_disable(self):
        self._apply_broken()
        buttons = self._row_buttons()
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].text(), "重新启用")
        self.assertTrue(buttons[0].isEnabled())

    def test_click_repair_confirms_and_starts(self):
        from unittest.mock import patch

        self._apply_broken()
        buttons = self._row_buttons()
        with patch("modules.main_pages.packet_capture.openwrt.router_signal_page.ConfirmDialog") as dialog:
            dialog.Accepted = 1
            dialog.return_value.exec.return_value = 1
            buttons[0].click()
        self.service.repair.assert_called_once_with("wifinet1", confirmed=True)

    def test_click_repair_cancel_never_starts(self):
        from unittest.mock import patch

        self._apply_broken()
        buttons = self._row_buttons()
        with patch("modules.main_pages.packet_capture.openwrt.router_signal_page.ConfirmDialog") as dialog:
            dialog.Accepted = 1
            dialog.return_value.exec.return_value = 0
            buttons[0].click()
        self.service.repair.assert_not_called()

    def test_healthy_row_keeps_disable(self):
        healthy = RouterSignal(section="wifinet0", ssid="Home", mode="ap", radio="radio0",
                               band="2g", disabled=False, radio_disabled=False, running="active")
        self.service.snapshot = SignalSnapshot(
            connected=True, busy=False, stale=False,
            inventory=SignalInventory(rows=(healthy,)),
        )
        self.page.apply_snapshot(self.service.snapshot)
        self.assertEqual([button.text() for button in self._row_buttons()], ["禁用"])

    def _real_service(self):
        from PySide6.QtCore import QObject, Signal
        from modules.capture_services.router_signal_service import RouterSignalService
        from modules.capture_services.task_controller import CaptureTaskController

        class Owner(QObject):
            openwrtSnapshotChanged = Signal(object)

            def __init__(self):
                super().__init__()
                self.task_controller = CaptureTaskController(self)
                self.openwrt_backend = Mock()
                self.openwrt_backend.command_runner = Mock()

        return RouterSignalService(Owner())

    def test_repair_gate_and_dispatch(self):
        from dataclasses import replace

        service = self._real_service()
        broken = RouterSignal(section="wifinet1", ssid="s", mode="ap", radio="radio1",
                              band="5g", disabled=False, radio_disabled=False, running="inactive")
        service.snapshot = SignalSnapshot(
            connected=True, busy=False, stale=False,
            inventory=SignalInventory(rows=(broken,)))
        service._start = Mock(return_value=True)
        self.assertTrue(service.repair("wifinet1", confirmed=True))
        service._start.assert_called_once_with(("__repair__", "wifinet1"))
        for bad_kwargs in ({"disabled": True}, {"running": "active"}, {"radio_disabled": True}):
            row = replace(broken, **bad_kwargs)
            service.snapshot = replace(service.snapshot, inventory=SignalInventory(rows=(row,)))
            service._start.reset_mock()
            self.assertFalse(service.repair("wifinet1", confirmed=True))
            service._start.assert_not_called()
        self.assertFalse(service.repair("wifinet1", confirmed=False))
        self.assertFalse(service.repair("nope", confirmed=True))


if __name__ == "__main__":
    unittest.main()