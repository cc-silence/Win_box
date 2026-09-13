"""目标树真实手势、名称输入和主题像素的定向回归。"""

import unittest
import time
from threading import Event
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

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
        self.assertEqual(len(tree.selectionModel().selectedIndexes()), tree.columnCount() * len(tree.selectedItems()))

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

    def test_row_keyboard_all_clear_selection_does_not_persist_checks(self):
        before = self.service.snapshot
        QTest.keyClick(self.tree, Qt.Key_A, Qt.ControlModifier)
        self.assertEqual(len(self.tree.selectedItems()), 8)
        self.assertEqual(self.service.snapshot, before)
        self.tree.clearSelection()
        self.assertEqual(len(self.tree.selectedItems()), 0)
        self.assertEqual(self.service.snapshot, before)

    def test_group_delete_menu_and_delete_key_include_all_selected_groups(self):
        emitted = []
        self.tree.groupDeleteRequested.connect(lambda groups, targets: emitted.append((groups, targets)))
        self.tree.clearSelection()
        for identity in ("g", "empty"):
            self.tree._items[identity].setSelected(True)
        def factory(parent, _light):
            menu = QMenu(parent)
            menu.exec = lambda _point: next(a for a in menu.actions() if a.text() == "删除分组及组内信号")
            return menu
        with patch("modules.dialog_theme.create_themed_menu", factory):
            self.tree._open_menu(self.point("g", 0))
        self.assertEqual(set(emitted[-1][0]), {"g", "empty"})
        QTest.keyClick(self.tree, Qt.Key_Delete)
        self.assertEqual(len(emitted), 2)
        self.assertEqual(set(emitted[-1][0]), {"g", "empty"})

    def test_group_delete_confirmation_freezes_groups_and_extra_rows(self):
        from .crack_page import CrackPage
        service = SimpleNamespace(is_busy=False, snapshot=self.service.snapshot,
                                  delete_groups=Mock(return_value=True))
        host = SimpleNamespace(service=service)
        expected = tuple(t.target_id for t in service.snapshot.targets
                         if t.group_id == "g" or t.target_id == "0")
        with patch("modules.common_widgets.common_dialogs.ConfirmDialog") as dialog:
            dialog.Accepted = 1
            dialog.return_value.Accepted = 1
            dialog.return_value.exec.return_value = 0
            CrackPage._delete_groups(host, ("g", "empty"), ("0",))
            service.delete_groups.assert_not_called()
            dialog.return_value.exec.return_value = 1
            CrackPage._delete_groups(host, ("g", "empty"), ("0",))
            service.delete_groups.assert_called_once_with(("g", "empty"), expected)

    def test_collapsed_groups_accept_local_drop_without_reading_filesystem(self):
        from pathlib import Path
        from PySide6.QtCore import QMimeData, QUrl
        from PySide6.QtGui import QDropEvent
        for identity in ("g", "empty"):
            self.tree._items[identity].setExpanded(False)
        self.app.processEvents()
        received = []
        self.tree.filesDropped.connect(received.append)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.root / "folder"))])
        point = QPoint(150, self.tree.viewport().height() - 10)
        with patch.object(Path, "is_dir", side_effect=AssertionError("Drop hit testing must not access disk")):
            enter = QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(self.tree.viewport(), enter)
            self.assertTrue(enter.isAccepted())
            drop = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(self.tree.viewport(), drop)
            self.assertTrue(drop.isAccepted())
        self.assertEqual([tuple(Path(p) for p in paths) for paths in received], [(self.root / "folder",)])

    def test_check_menu_group_batches_once_without_changing_row_selection(self):
        self.tree._items["0"].setSelected(True)
        rows = self.tree.selected_target_ids()
        labels = ("勾选所有未跑出密码的信号", "勾选所有未跑完和待跑的信号")
        for label, expected in ((labels[1], {"1", "2"}),
                                (labels[0], {"1", "2", "3", "4"})):
            def factory(parent, _light):
                menu = QMenu(parent)
                def choose(_point):
                    actions = menu.actions()
                    positions = [next(i for i, a in enumerate(actions) if a.text() == text) for text in labels]
                    self.assertEqual(positions, list(range(positions[0], positions[0] + 2)))
                    action = next(a for a in actions if a.text() == label)
                    action.trigger()
                    return action
                menu.exec = choose
                return menu
            with patch("modules.dialog_theme.create_themed_menu", factory), \
                    patch.object(self.service, "_persist_targets", wraps=self.service._persist_targets) as save:
                self.tree._open_menu(self.point("0"))
                self.assertEqual(save.call_count, 1)
            self.assertEqual({t.target_id for t in self.service.snapshot.targets if t.selected}, expected)
            self.assertEqual(self.tree.selected_target_ids(), rows)

    def test_password_status_selection_highlights_rows_without_changing_checks(self):
        before = self.service.snapshot
        for cracked, expected in ((True, {"0", "5"}), (False, {"1", "2", "3", "4"})):
            self.tree._select_password_status(cracked)
            self.assertEqual(set(self.tree.selected_target_ids()), expected)
            self.assertEqual(self.service.snapshot, before)

    def test_clear_finished_categories_require_confirmation(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage
        service = SimpleNamespace(is_busy=False, snapshot=self.service.snapshot,
                                  clear_finished=Mock(return_value=1))
        host = SimpleNamespace(crack_service=service, _save_crack_settings=Mock(), crack_info_panel=Mock())
        with patch("modules.main_pages.packet_capture_page.ConfirmDialog") as dialog:
            dialog.Accepted = 1
            for status in ("cracked", "exhausted"):
                dialog.return_value.exec.return_value = 0
                PacketCapturePage._clear_finished_crack_targets(host, status)
                service.clear_finished.assert_not_called()
                dialog.return_value.exec.return_value = 1
                PacketCapturePage._clear_finished_crack_targets(host, status)
                service.clear_finished.assert_called_once_with(status)
                service.clear_finished.reset_mock()

    def test_maintenance_completion_unlocks_new_group_without_folding(self):
        release = Event()
        try:
            self.service.cache_maintenance.start(lambda _cancel: release.wait(2))
            self.assertTrue(self.tree._busy)
            release.set()
            deadline = time.monotonic() + 3
            while self.service.cache_maintenance.active and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.001)
            self.assertFalse(self.service.cache_maintenance.active)
            self.assertFalse(self.tree._busy)
            group = self.tree._items["g"]
            expanded = group.isExpanded()
            desired = group.checkState(0) != Qt.Checked
            point = self.tree.checkbox_paint.indicator_rect(self.tree.indexFromItem(group, 0)).center()
            QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.assertEqual(group.isExpanded(), expanded)
            self.assertTrue(all(t.selected == desired for t in self.service.snapshot.targets if t.group_id == "g"))
        finally:
            release.set()

    def test_reset_completed_button_below_presets_preserves_history_and_other_states(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage
        before = tuple(replace(t, completed_preset_ids=("preset-one",)) for t in self.service.snapshot.targets)
        self.service._commit_structure(before)
        tools = self.work.tools
        tools.actionRequested.connect(lambda action: PacketCapturePage._handle_crack_action(
            SimpleNamespace(crack_service=self.service), action))
        with patch("modules.main_pages.packet_capture_page.ConfirmDialog") as dialog:
            dialog.Accepted = 1
            dialog.return_value.exec.return_value = 0
            tools.reset_button.click()
            self.assertEqual(self.service.snapshot.targets, before)
            dialog.return_value.exec.return_value = 1
            tools.reset_button.click()
        for old, target in zip(before, self.service.snapshot.targets):
            self.assertEqual(target.status, "pending" if old.status == "exhausted" else old.status)
            self.assertEqual(target.completed_preset_ids, old.completed_preset_ids)
            self.assertEqual(target.attempt, old.attempt)
        self.assertEqual(tools.reset_button.text(), "清除已跑完信号状态")
        layout = tools.layout()
        cleanup = tools.reset_button.parentWidget()
        self.assertEqual(cleanup.title(), "信号清理")
        self.assertEqual(layout.indexOf(cleanup), layout.indexOf(tools.preset_combo.parentWidget()) + 1)
        self.assertEqual([cleanup.layout().itemAt(i).widget() for i in range(3)],
                         [tools.reset_button, tools.remove_cracked_button, tools.remove_exhausted_button])


if __name__ == "__main__":
    unittest.main()
