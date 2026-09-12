"""真实 Qt 鼠标与原生滚动回归，不启动业务任务。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from PySide6.QtCore import QEvent, QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTreeWidget, QTreeWidgetItem
from modules.common_widgets.checkbox_paint import CheckboxPaintController


def move(view, point):
    QApplication.sendEvent(view.viewport(), QMouseEvent(
        QEvent.MouseMove, QPointF(point), QPointF(view.viewport().mapToGlobal(point)),
        Qt.NoButton, Qt.LeftButton, Qt.NoModifier))


def wait(milliseconds):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


class CheckboxPaintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = QTreeWidget()
        self.view.setRootIsDecorated(False)
        self.view.resize(420, 260)
        self.items = []
        for row in range(100):
            item = QTreeWidgetItem(self.view, [f"row {row:03}"])
            item.setCheckState(0, Qt.Unchecked)
            self.items.append(item)
        self.finished = []
        self.paint = CheckboxPaintController(self.view, on_finished=lambda: self.finished.append(True))
        self.view.show()
        self.app.processEvents()

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def point(self, row):
        return self.paint.indicator_rect(self.view.indexFromItem(self.items[row])).center()

    def test_press_segment_reverse_release(self):
        first, last = self.point(0), self.point(6)
        QTest.mousePress(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        self.assertEqual(self.items[0].checkState(0), Qt.Checked)
        move(self.view, last)
        move(self.view, first)
        self.assertEqual([i.checkState(0) for i in self.items[:7]], [Qt.Checked] * 7)
        self.assertEqual(self.finished, [])
        QTest.mouseRelease(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        self.assertEqual(self.finished, [True])
        QTest.mouseClick(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        self.assertEqual(self.items[0].checkState(0), Qt.Unchecked)

    def test_stationary_native_edge_scroll_paints(self):
        first = self.point(0)
        QTest.mousePress(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        edge = QPoint(first.x(), self.view.viewport().height() - 2)
        move(self.view, edge)
        bar = self.view.verticalScrollBar()
        before = bar.value()
        wait(900)
        self.assertGreater(bar.value(), before)
        at_edge = self.view.indexAt(edge)
        self.assertGreater(at_edge.row(), 10)
        self.assertTrue(all(i.checkState(0) == Qt.Checked for i in self.items[:at_edge.row() + 1]))
        self.assertEqual(self.view.selectedItems(), [])
        QTest.mouseRelease(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, edge)
        stopped = bar.value()
        wait(150)
        self.assertEqual(bar.value(), stopped)

    def test_hide_and_reset_restore_sorting(self):
        self.view.setSortingEnabled(True)
        QTest.mousePress(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, self.point(0))
        self.assertFalse(self.view.isSortingEnabled())
        self.view.hide()
        self.assertFalse(self.paint.active)
        self.assertTrue(self.view.isSortingEnabled())
        self.view.show()
        self.app.processEvents()
        QTest.mousePress(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, self.point(0))
        self.view.clear()
        self.assertFalse(self.paint.active)
        self.assertTrue(self.view.isSortingEnabled())

    def test_stationary_top_edge_and_escape(self):
        self.view.scrollToItem(self.items[70], QTreeWidget.PositionAtCenter)
        self.app.processEvents()
        first = self.point(70)
        QTest.mousePress(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        edge = QPoint(first.x(), 2)
        move(self.view, edge)
        before = self.view.verticalScrollBar().value()
        wait(750)
        self.assertLess(self.view.verticalScrollBar().value(), before)
        index = self.view.indexAt(edge)
        self.assertEqual(Qt.CheckState(index.data(Qt.CheckStateRole)), Qt.Checked)
        QTest.keyClick(self.view, Qt.Key_Escape)
        self.assertFalse(self.paint.active)

    def test_per_hit_guard_and_noncheckbox_drag_selection(self):
        allowed = [True]
        self.paint.can_edit = lambda index: allowed[0] and index.row() != 2
        first, last = self.point(0), self.point(6)
        QTest.mousePress(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        move(self.view, last)
        self.assertEqual(self.items[2].checkState(0), Qt.Unchecked)
        allowed[0] = False
        move(self.view, self.point(8))
        self.assertEqual(self.items[8].checkState(0), Qt.Unchecked)
        QTest.mouseRelease(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, last)
        self.view.setSelectionMode(QTreeWidget.ExtendedSelection)
        first.setX(150)
        last.setX(150)
        QTest.mousePress(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        move(self.view, last)
        QTest.mouseRelease(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, last)
        self.assertGreater(len(self.view.selectedItems()), 1)
        self.assertFalse(self.paint.active)


if __name__ == "__main__":
    unittest.main()
