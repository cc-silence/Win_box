"""目标树真实手势、名称输入和主题像素的定向回归。"""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from modules.crack_services import test_ungrouped_targets as fixtures
from modules.common_widgets.test_checkbox_paint import move
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QInputMethodEvent, QMouseEvent, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QStyle, QStyleOptionViewItem
from .group_dialog import GroupNameDialog


class TargetInteractionTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.UngroupedTargetsTests.setUpClass.__func__)
    setUp = fixtures.UngroupedTargetsTests.setUp
    tearDown = fixtures.UngroupedTargetsTests.tearDown

    def point(self, identity, column=2):
        return self.tree.visualRect(self.tree.indexFromItem(self.tree._items[identity], column)).center()

    def test_unselected_drag_ctrl_shift_and_selected_move(self):
        tree = self.tree
        tree.clearSelection()
        checks = [t.selected for t in self.service.snapshot.targets]
        with patch.object(tree, "startDrag") as drag:
            QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, self.point("1"))
            self.assertFalse(tree._selection_band.isVisible())
            move(tree, self.point("5"))
            self.assertTrue(tree._selection_band.isVisible())
            self.assertEqual(tree._selection_band.geometry(), QRect(self.point("1"), self.point("5")).normalized())
            QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, self.point("5"))
            self.assertFalse(tree._selection_band.isVisible())
            self.assertEqual(set(tree.selected_target_ids()), {"1", "3", "5"})
            drag.assert_not_called()
            QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.ControlModifier, self.point("4"))
            self.assertEqual(set(tree.selected_target_ids()), {"1", "3", "5", "4"})
            QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, self.point("1"))
            QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.ShiftModifier, self.point("3"))
            end = self.point("5")
            QApplication.sendEvent(tree.viewport(), QMouseEvent(QEvent.MouseMove, QPointF(end),
                QPointF(tree.viewport().mapToGlobal(end)), Qt.NoButton, Qt.LeftButton, Qt.ShiftModifier))
            QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.ShiftModifier, end)
            self.assertEqual(set(tree.selected_target_ids()), {"1", "3", "5"})
            drag.assert_not_called()
            QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, self.point("3"))
            move(tree, self.point("2"))
            move(tree, self.point("4"))
            self.assertFalse(tree._selection_band.isVisible())
            self.assertEqual(drag.call_count, 1)
            QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, self.point("2"))
        self.assertEqual([t.selected for t in self.service.snapshot.targets], checks)
        self.assertFalse(tree.checkbox_paint.active)
        self.assertEqual(len(tree.selectionModel().selectedIndexes()), 6 * len(tree.selectedItems()))

    def test_group_and_leaf_checks_preserve_row_selection(self):
        tree = self.tree
        tree._items["0"].setSelected(True)
        selected = tree.selected_target_ids()
        for identity, column in (("g", 0), ("2", 1)):
            point = tree.checkbox_paint.indicator_rect(tree.indexFromItem(tree._items[identity], column)).center()
            with patch.object(self.service, "_persist_targets", wraps=self.service._persist_targets) as save:
                QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.ControlModifier, point)
                self.assertFalse(tree._selection_band.isVisible())
                self.assertEqual(save.call_count, 1)
            self.assertEqual(tree.selected_target_ids(), selected)
        self.assertEqual(tree._items["2"].text(1), "未跑完")
        self.assertIsNone(tree._items["2"].data(2, Qt.CheckStateRole))
        self.assertEqual(tree.treePosition(), 0)
        self.assertTrue(tree._items["g"].isFirstColumnSpanned())

    def test_focus_option_removed_for_all_cells_keyboard_selection_preserved(self):
        tree = self.tree
        for identity in tree._items:
            for column in range(tree.columnCount()):
                option = QStyleOptionViewItem()
                tree.initViewItemOption(option)
                option.state |= QStyle.State_HasFocus
                tree.itemDelegate().initStyleOption(option, tree.indexFromItem(tree._items[identity], column))
                self.assertFalse(option.state & QStyle.State_HasFocus)
        self.assertNotEqual(tree.focusPolicy(), Qt.NoFocus)
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, self.point("1"))
        QTest.keyClick(tree, Qt.Key_Down, Qt.ShiftModifier)
        self.assertEqual(set(tree.selected_target_ids()), {"1", "3"})

    def test_selection_band_scroll_clamp_and_cancellation(self):
        tree = self.tree
        tree.setFixedHeight(120)
        self.app.processEvents()
        for cancel in ("escape", "leave", "disabled", "reset", "busy"):
            tree.setEnabled(True)
            tree._busy = False
            tree.verticalScrollBar().setValue(0)
            tree.clearSelection()
            start = self.point("0")
            QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, start)
            end = QPoint(start.x() + 80, tree.viewport().height() - 2)
            move(tree, end)
            self.assertTrue(tree._selection_band.isVisible(), cancel)
            origin = QPoint(tree._selection_origin)
            tree.verticalScrollBar().setValue(tree.verticalScrollBar().maximum())
            expected = origin - QPoint(tree.horizontalOffset(), tree.verticalOffset())
            expected.setY(max(0, expected.y()))
            self.assertEqual(tree._selection_band.geometry(), QRect(expected, end).normalized())
            self.assertTrue(tree.viewport().rect().contains(tree._selection_band.geometry()))
            if cancel == "escape":
                QTest.keyClick(tree, Qt.Key_Escape)
            elif cancel == "leave":
                QApplication.sendEvent(tree.viewport(), QEvent(QEvent.Leave))
            elif cancel == "disabled":
                tree.setEnabled(False)
            elif cancel == "reset":
                tree.clear()
            else:
                tree.set_targets(self.service.snapshot.targets, busy=True, groups=self.service.snapshot.groups)
            self.assertFalse(tree._selection_band.isVisible(), cancel)
            if cancel == "reset":
                tree._items = {}
                tree._structure = None
                tree.set_targets(self.service.snapshot.targets, groups=self.service.snapshot.groups)
            QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, end)

    def test_active_background_contiguous_at_indent_and_column_edges(self):
        tree = self.tree
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        before = self.service.snapshot
        active = replace(before, task_state="running", targets=tuple(
            replace(t, status="running") if t.target_id == "1" else t for t in before.targets))
        self.service.snapshot = active
        for light in (False, True):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            self.work.apply_snapshot(active)
            self.app.processEvents()
            image = tree.viewport().grab().toImage()
            ratio = image.devicePixelRatio()
            y = tree.visualItemRect(tree._items["1"]).top() + 2
            expected = tree._active_palette.palette().color(QPalette.Window)
            xs = [0, 1, tree.indentation() - 1, tree.indentation() + 1]
            for column in range(1, 6):
                x = tree.header().sectionViewportPosition(column)
                xs.extend((x - 1, x, x + 1))
            for x in xs:
                self.assertEqual(image.pixelColor(round(x * ratio), round(y * ratio)), expected, (light, x, y))

    def test_native_drag_feedback_has_only_insertion_line(self):
        tree = self.tree
        tree._items["0"].setSelected(True)
        mime = tree.mimeData(tree.selectedItems())
        class Enter(QDragEnterEvent):
            def source(self):
                return tree
        class Move(QDragMoveEvent):
            def source(self):
                return tree
        point = self.point("3")
        enter = Enter(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(tree.viewport(), enter)
        self.assertTrue(enter.isAccepted())
        for identity in ("3", "g"):
            point = self.point(identity, 0 if identity == "g" else 2)
            baseline = tree.viewport().grab().toImage()
            event = Move(point, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(tree.viewport(), event)
            self.assertTrue(event.isAccepted())
            self.assertFalse(tree.showDropIndicator())
            self.assertIsNotNone(tree._drop_line)
            left, y = tree._drop_line
            image = tree.viewport().grab().toImage()
            ratio = image.devicePixelRatio()
            self.assertIn(tree.palette().color(QPalette.Highlight), [
                image.pixelColor(round((left + 1) * ratio), int(y * ratio) + offset)
                for offset in (-1, 0, 1)])
            # 反馈不应在每格内部增加矩形边界。
            rect = tree.visualItemRect(tree._items[identity])
            for column in range(1, 6):
                x = tree.header().sectionViewportPosition(column)
                pixel = QPoint(round(x * ratio), round(rect.center().y() * ratio))
                self.assertEqual(image.pixelColor(pixel), baseline.pixelColor(pixel))
            tree._drop_line = None

    def test_name_keyboard_input_submit_save_rebuild(self):
        for name in ("Alpha 123 !-_.", "混合 Ab12 空格!", "纯中文"):
            dialog = GroupNameDialog(self.service.snapshot.groups[0].name, self.work)
            try:
                dialog.show()
                self.app.processEvents()
                self.assertIs(QApplication.focusWidget(), dialog.edit)
                self.assertEqual(dialog.edit.selectedText(), self.service.snapshot.groups[0].name)
                if name.isascii():
                    QTest.keyClicks(dialog.edit, name)
                else:
                    event = QInputMethodEvent()
                    event.setCommitString(name)
                    QApplication.sendEvent(dialog.edit, event)
                self.assertEqual(dialog.edit.text(), name)
                accept = dialog.findChild(QPushButton, "settingsPrimaryButton")
                cancel = dialog.findChild(QPushButton, "settingsSecondaryButton")
                self.assertGreaterEqual(cancel.x() - accept.geometry().right() - 1, 8)
                QTest.keyClick(dialog.edit, Qt.Key_Return)
                self.assertEqual(dialog.result(), dialog.Accepted)
                self.assertTrue(self.service.rename_group("g", dialog.edit.text()))
                self.assertTrue(self.tree._items["g"].text(0).startswith(name))
                saved = self.service._state_store.load_state()
                self.assertEqual(saved["groups"][0]["name"], name)
                self.assertEqual(saved["groups"][0]["group_id"], "g")
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_row_menu_all_none_does_not_persist_checks(self):
        before = self.service.snapshot
        for label, count in (("全选", 8), ("取消全选", 0)):
            def factory(parent, _light):
                menu = QMenu(parent)
                def choose(_point):
                    action = next(a for a in menu.actions() if a.text() == label)
                    action.trigger()
                    return action
                menu.exec = choose
                return menu
            with patch("modules.dialog_theme.create_themed_menu", factory):
                self.tree._open_menu(self.point("g", 0))
            self.assertEqual(len(self.tree.selectedItems()), count)
            self.assertEqual(self.service.snapshot, before)


if __name__ == "__main__":
    unittest.main()
