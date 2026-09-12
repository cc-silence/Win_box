"""目标树反馈和设备行宽度的离屏验收，不启动计算任务。"""

import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem
from modules import resources_rc
from modules.crack_services.crack_service import CrackService
from modules.crack_services.models import CrackProgress, CrackTarget, TargetGroup
from ..capture_page_styles import CapturePageStyleManager
from .crack_target_table import CrackTargetTable
from .crack_work_page import CrackWorkPage


class TargetDeviceVisualTests(unittest.TestCase):
    """使用真实字体、鼠标事件和主题检查局部布局。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not QFontDatabase.families():
            QFontDatabase.addApplicationFont(os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "msyh.ttc"))
        cls.app.setFont(QFont("Microsoft YaHei", 9))

    def test_device_reservations_and_partial_updates(self):
        service = CrackService()
        page = CrackWorkPage(service)
        page.setFont(QFont("Microsoft YaHei", 10))
        try:
            styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
            for light in (False, True):
                page.setStyleSheet(styles._capture_stylesheet(light))
                for width in (760, 1000):
                    page.resize(width, 600)
                    page.show()
                    for name in ("", "NVIDIA GeForce RTX 5060 Ti", "Full GPU model " * 20):
                        progress = CrackProgress(hw=name, temperature="55°C", utilization="100.0%",
                                                 core_clock="2805 MHz", memory_capacity="16.0 GB")
                        service.snapshot = replace(service.snapshot, progress=progress)
                        page.apply_snapshot(service.snapshot)
                        self.app.processEvents()
                        self.assertEqual(page.width(), width)
                        self.assertLessEqual(page.hw_label.width(), 280)
                        self.assertGreater(page.hw_label.width(), 0)
                        self.assertEqual(page.hw_label.text(), name or "—")
                        self.assertEqual(page.hw_label.toolTip(), name or "—")
                        widgets = []
                        for key in page._device_values:
                            label = page._device_values[key]
                            if label.isVisible():
                                widgets.extend((page._device_fields[key], label))
                                if key != "hw":
                                    self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                        for left, right in zip(widgets, widgets[1:]):
                            self.assertGreaterEqual(right.x() - left.geometry().right() - 1, 6,
                                (width, page.device_grid.width(), [(w.text(), w.geometry()) for w in widgets]))
                        self.assertLessEqual(widgets[-1].geometry().right(), page.device_grid.width())
                        geometry = [w.geometry() for w in widgets]
                        service.snapshot = replace(service.snapshot, progress=replace(progress, temperature="56°C"))
                        page.apply_snapshot(service.snapshot)
                        self.app.processEvents()
                        self.assertEqual(geometry, [w.geometry() for w in widgets])
                    service.snapshot = replace(service.snapshot, progress=CrackProgress(hw="CPU", workers="16"))
                    page.apply_snapshot(service.snapshot)
                    self.app.processEvents()
                    self.assertEqual([k for k, v in page._device_values.items() if v.isVisible()], ["hw", "workers"])
        finally:
            service.snapshotChanged.disconnect(page.apply_snapshot)
            page.close()
            page.deleteLater()
            service.deleteLater()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_tree_real_drag_focus_and_signal_roles(self):
        tree = CrackTargetTable()
        try:
            targets = tuple(CrackTarget(target_id=str(i), hash_file=str(i), ssid="same signal",
                                       group_id="g" if i else "") for i in range(12))
            tree.set_targets(targets, groups=(TargetGroup("g", "Group"),))
            tree.resize(1000, 450)
            tree.show()
            self.app.processEvents()
            styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
            for light in (False, True):
                tree.setStyleSheet(styles._capture_stylesheet(light))
                tree.set_light_theme(light)
                self.assertFalse(tree._items["g"].icon(0).isNull())
                for active in (False, True):
                    tree.set_targets(tuple(replace(t, status="running") for t in targets), busy=active,
                                     groups=(TargetGroup("g", "Group"),))
                    for item in tree._items.values():
                        for column in range(6):
                            option = QStyleOptionViewItem()
                            tree.initViewItemOption(option)
                            option.state |= QStyle.State_HasFocus | QStyle.State_Selected
                            tree.itemDelegate().initStyleOption(option, tree.indexFromItem(item, column))
                            self.assertFalse(option.state & QStyle.State_HasFocus)
                    root = tree._items["0"]
                    child = tree._items["1"]
                    self.assertEqual(root.data(2, Qt.DisplayRole), child.data(2, Qt.DisplayRole))
                    # 同文不同缩进在实际画布上必须可见。
                    images = [tree.viewport().grab(tree.visualRect(tree.indexFromItem(item, 2))).toImage()
                              for item in (root, child)]
                    self.assertNotEqual(*images)
                tree.set_targets(targets, groups=(TargetGroup("g", "Group"),))
                tree.clearSelection()
                start = tree.visualRect(tree.indexFromItem(tree._items["0"], 2)).center()
                end = tree.visualRect(tree.indexFromItem(tree._items["5"], 2)).center() + QPoint(30, 0)
                QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, start)
                self.assertFalse(tree._selection_band.isVisible())
                QTest.mouseMove(tree.viewport(), end, 20)
                self.app.processEvents()
                self.assertTrue(tree._selection_band.isVisible())
                self.assertEqual(tree._selection_band.geometry(), QRect(start, end).normalized())
                band_pixels = tree.viewport().grab().toImage()
                tree._selection_band.hide()
                self.assertNotEqual(band_pixels, tree.viewport().grab().toImage())
                tree._selection_band.show()
                QApplication.sendEvent(tree.viewport(), QEvent(QEvent.Leave))
                self.assertTrue(tree._selection_band.isVisible())
                QTest.keyClick(tree, Qt.Key_Escape)
                self.assertFalse(tree._selection_band.isVisible())
                QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, end)
                for cancel in ("release", "disable", "reset"):
                    tree.clearSelection()
                    QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, start)
                    QTest.mouseMove(tree.viewport(), end, 20)
                    self.assertTrue(tree._selection_band.isVisible())
                    if cancel == "disable":
                        tree.setEnabled(False)
                    elif cancel == "reset":
                        tree.clear()
                        tree._items = {}
                        tree._structure = None
                        tree.set_targets(targets, groups=(TargetGroup("g", "Group"),))
                    else:
                        QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, end)
                    self.assertFalse(tree._selection_band.isVisible())
                    tree.setEnabled(True)
                    QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, end)
                check = tree.checkbox_paint.indicator_rect(tree.indexFromItem(tree._items["1"], 1)).center()
                QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, check)
                QTest.mouseMove(tree.viewport(), end, 20)
                self.assertFalse(tree._selection_band.isVisible())
                QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, end)
                tree._items["0"].setSelected(True)
                with patch.object(tree, "startDrag") as drag:
                    QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, start)
                    QTest.mouseMove(tree.viewport(), end, 20)
                    QTest.mouseMove(tree.viewport(), end + QPoint(5, 5), 20)
                    self.assertFalse(tree._selection_band.isVisible())
                    self.assertTrue(drag.called)
                    QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, end)
            self.assertNotEqual(tree.focusPolicy(), Qt.NoFocus)
        finally:
            tree.close()
            tree.deleteLater()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_band_clips_and_tracks_scrolled_origin(self):
        """原生滚动改变内容偏移时，框选锚点继续绑定按下的内容位置。"""
        tree = CrackTargetTable()
        try:
            tree.set_targets(tuple(CrackTarget(target_id=str(i), hash_file=str(i)) for i in range(40)))
            tree.resize(760, 180)
            tree.show()
            self.app.processEvents()
            start = tree.visualRect(tree.indexFromItem(tree._items["0"], 2)).center()
            end = QPoint(start.x() + 40, tree.viewport().height() - 2)
            QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, start)
            QTest.mouseMove(tree.viewport(), end, 20)
            self.assertTrue(tree._selection_band.isVisible())
            origin = QPoint(tree._selection_origin)
            tree.verticalScrollBar().setValue(tree.verticalScrollBar().maximum())
            self.app.processEvents()
            expected = origin - QPoint(tree.horizontalOffset(), tree.verticalOffset())
            expected.setY(max(0, expected.y()))
            self.assertEqual(tree._selection_band.geometry(), QRect(expected, end).normalized())
            self.assertTrue(tree.viewport().rect().contains(tree._selection_band.geometry()))
            QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, end)
            self.assertFalse(tree._selection_band.isVisible())
        finally:
            tree.close()
            tree.deleteLater()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
