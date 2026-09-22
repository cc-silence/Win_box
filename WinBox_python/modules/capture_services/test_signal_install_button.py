"""信号页“安装中→取消安装”按钮切换离屏回归。

只构造页面空壳并驱动 apply_snapshot，不建真实服务、不发网络命令。
"""

import os
import sys
import unittest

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


if __name__ == "__main__":
    unittest.main()