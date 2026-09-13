"""GPU 设置下拉的真实离屏弹出、选择与屏幕边界验收。"""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal, Qt, QEvent
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from ..capture_page_styles import CapturePageStyleManager
from .crack_settings_page import CrackSettingsPage
from modules.crack_services.models import CrackDevice


class DeviceService(QObject):
    """仅回放设备快照，不启动服务或写入配置。"""

    devicesChanged = Signal(object)
    snapshotChanged = Signal(object)
    snapshot = SimpleNamespace(devices=(), task_state="idle")
    is_busy = False


class GpuPopupTests(unittest.TestCase):
    """核对实际窗口几何和鼠标选中后的设备 ID。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_snapshot_font_screen_and_selection(self):
        service = DeviceService()
        page = CrackSettingsPage(service, {"compute_mode": "gpu"})
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        try:
            page.resize(760, 600)
            page.show()
            combo = page.gpu_combo
            for light in (False, True):
                page.setStyleSheet(styles._capture_stylesheet(light))
                for points in (9, 14):
                    combo.setFont(QFont("Microsoft YaHei", points))
                    for name in ("GPU", "NVIDIA GeForce RTX 5090", "NVIDIA GeForce RTX 5090 Workstation Extended Edition",
                                 "Full GPU model " * 100, "GPU"):
                        with self.subTest(light=light, points=points, length=len(name)):
                            devices = tuple(CrackDevice(kind="gpu", name=name, vendor="NVIDIA",
                                backend="OpenCL", device_id=str(i), pci_address=f"{i:02x}:00.0") for i in range(20))
                            service.devicesChanged.emit(devices)
                            combo.setCurrentIndex(0)
                            combo.setItemIcon(2, page.style().standardIcon(QStyle.SP_ComputerIcon))
                            combo.setItemData(2, Qt.Checked, Qt.CheckStateRole)
                            self.app.processEvents()
                            collapsed = combo.size()
                            hint = combo.sizeHint()
                            page_width = page.width()
                            combo.showPopup()
                            self.app.processEvents()
                            view = combo.view()
                            popup = view.window()
                            self.assertTrue(popup.isVisible())
                            self.assertTrue(combo.screen().availableGeometry().contains(popup.geometry()),
                                            (combo.screen().availableGeometry(), popup.geometry()))
                            self.assertEqual(combo.size(), collapsed)
                            self.assertEqual(combo.sizeHint(), hint)
                            self.assertLessEqual(combo.width(), 280)
                            self.assertEqual(page.width(), page_width)
                            self.assertFalse(combo.isEditable())
                            option = QStyleOptionViewItem()
                            view.initViewItemOption(option)
                            index = combo.model().index(2, 0)
                            required = view.itemDelegate().sizeHint(option, index).width()
                            frame = popup.windowHandle().frameMargins()
                            available = (combo.screen().availableGeometry().width() - frame.left() - frame.right()
                                         - (popup.width() - view.viewport().width()))
                            if required <= available:
                                self.assertGreaterEqual(view.viewport().width(), required)
                            else:
                                self.assertEqual(popup.width(), combo.screen().availableGeometry().width()
                                                 - frame.left() - frame.right())
                            self.assertEqual(index.data(Qt.ToolTipRole), combo.itemText(2))
                            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier,
                                             view.visualRect(index).intersected(view.viewport().rect()).center())
                            self.app.processEvents()
                            self.assertEqual(combo.currentData(), "1")
                            self.assertEqual(page.collect_settings()["gpu_device"], "1")
                            self.assertEqual(combo.toolTip(), combo.currentText())
                            self.assertFalse(popup.isVisible())
            settings = page.collect_settings()
            page.load_settings(settings)
            self.assertEqual(combo.currentData(), "1")
            page._apply_busy_state(SimpleNamespace(task_state="running"))
            combo.showPopup()
            self.app.processEvents()
            self.assertTrue(combo.view().window().isVisible())
            self.assertEqual(page.collect_settings(), settings)
            combo.hidePopup()
        finally:
            page.close()
            page.deleteLater()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
