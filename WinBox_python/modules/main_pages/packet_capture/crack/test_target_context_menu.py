"""目标右键菜单、原子建组与命名弹窗的离屏定向验收。"""

import unittest
from dataclasses import replace
from unittest.mock import patch

from modules.crack_services import test_ungrouped_targets as fixtures
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton
from modules.dialog_theme import create_themed_menu
from modules.common_widgets.frameless_dialog import FramelessDialog
from .crack_page import CrackPage
from .group_dialog import GroupNameDialog


class TargetContextMenuTests(unittest.TestCase):
    """复用临时状态存储，只创建局部工作页，不启动主窗口或任务。"""

    setUpClass = classmethod(fixtures.UngroupedTargetsTests.setUpClass.__func__)
    setUp = fixtures.UngroupedTargetsTests.setUp
    tearDown = fixtures.UngroupedTargetsTests.tearDown

    def select(self, *identities):
        self.tree.clearSelection()
        for identity in identities:
            self.tree._items[identity].setSelected(True)

    def menu(self, label=None, identity="1", inspect=None):
        """构造真实主题菜单，仅替换阻塞的 exec 并派发实际 QAction。"""
        def factory(parent, light):
            menu = create_themed_menu(parent, light)
            def choose(_point):
                if inspect:
                    inspect(menu)
                if label is None:
                    return None
                action = next(a for a in menu.actions() if a.text() == label)
                if action.isEnabled():
                    action.trigger()
                return action
            menu.exec = choose
            return menu
        point = (self.tree.visualItemRect(self.tree._items[identity]).center()
                 if identity else QPoint(10, self.tree.viewport().height() - 2))
        with patch("modules.dialog_theme.create_themed_menu", factory):
            self.tree._open_menu(point)

    def test_leaf_menu_order_and_separators(self):
        self.select("1", "2")
        def inspect(menu):
            sections = [[]]
            for action in menu.actions():
                if action.isSeparator():
                    sections.append([])
                else:
                    sections[-1].append(action.text())
            self.assertEqual(sections, [
                ["勾选选中的信号", "取消勾选选中的信号"],
                ["选择所有未跑出密码的信号", "选择所有已经跑出密码的信号"],
                ["勾选所有未跑出密码的信号", "勾选所有未跑完和待跑的信号"],
                ["以选中的信号新建分组", "移动到分组"],
                ["导出包（2）…"],
                ["清除选中信号的状态（2）", "清除已跑字典预设记录（2）"],
                ["移除所有已跑出信号", "移除所有已跑完信号", "删除选中（2）"],
            ])
            self.assertTrue(menu.styleSheet())
        self.menu(inspect=inspect)

    def test_selected_checks_only_leaf_ids_sorted_masked_one_save(self):
        self.service.move_targets(("2",), "empty")
        self.service.set_group_expanded("empty", True)
        self.tree._sort_clicked(1)
        self.tree.set_masked(True, True)
        self.select("1", "2", "g")
        before = {t.target_id: t for t in self.service.snapshot.targets}
        for checked, label in ((False, "取消勾选选中的信号"), (True, "勾选选中的信号")):
            with patch.object(self.service._state_store, "save", wraps=self.service._state_store.save) as save:
                self.menu(label)
                self.assertEqual(save.call_count, 1)
            self.assertEqual(set(self.tree.selected_target_ids()), {"1", "2"})
            for target in self.service.snapshot.targets:
                self.assertEqual(target, replace(before[target.target_id], selected=checked)
                                 if target.target_id in {"1", "2"} else before[target.target_id])
            self.assertEqual(len(self.tree.selectionModel().selectedIndexes()),
                             self.tree.columnCount() * len(self.tree.selectedItems()))

    def test_right_click_selected_unselected_group_and_blank(self):
        self.select("1", "2")
        self.menu()
        self.assertEqual(set(self.tree.selected_target_ids()), {"1", "2"})
        point = self.tree.visualItemRect(self.tree._items["1"]).center()
        QTest.mouseClick(self.tree.viewport(), Qt.RightButton, Qt.NoModifier, point)
        self.assertEqual(set(self.tree.selected_target_ids()), {"1", "2"})
        self.menu(identity="3")
        self.assertEqual(self.tree.selected_target_ids(), ("3",))
        self.menu(identity="g")
        self.assertEqual(self.tree.selected_target_ids(), ())
        self.assertEqual(self.tree.selectedItems(), [self.tree._items["g"]])
        self.select("1", "2")
        before = self.service.snapshot
        def inspect(menu):
            for label in ("勾选选中的信号", "取消勾选选中的信号", "以选中的信号新建分组"):
                self.assertFalse(next(a for a in menu.actions() if a.text() == label).isEnabled())
        self.menu(identity=None, inspect=inspect)
        self.assertEqual(self.service.snapshot, before)

    def test_group_creation_actual_page_wiring_dialog_accept_and_reopen(self):
        self.service.move_targets(("2",), "empty")
        self.service.set_group_expanded("empty", True)
        self.service.sort_targets(1, True)
        page = CrackPage(self.service, self.manager.load()["crack"])
        try:
            tree = page.work_page.targets
            tree._items["1"].setSelected(True)
            tree._items["2"].setSelected(True)
            tree.set_masked(True, True)
            before = {t.target_id: t for t in self.service.snapshot.targets}
            notifications = []
            self.service.targetsChanged.connect(lambda: notifications.append(True))
            def accept(dialog):
                self.assertIsInstance(dialog, FramelessDialog)
                dialog.edit.setText("  Empty  ")
                dialog.accept()
                return dialog.result()
            with patch.object(GroupNameDialog, "exec", accept), \
                    patch.object(self.service._state_store, "save", wraps=self.service._state_store.save) as save:
                tree.selectionGroupRequested.emit(tree.selected_target_ids())
                self.assertEqual(save.call_count, 1)
            group = self.service.snapshot.groups[-1]
            self.assertEqual(group.name, "Empty (2)")
            self.assertEqual(notifications, [True])
            self.assertEqual(set(tree.selected_target_ids()), {"1", "2"})
            for target in self.service.snapshot.targets:
                self.assertEqual(target, replace(before[target.target_id], group_id=group.group_id)
                                 if target.target_id in {"1", "2"} else before[target.target_id])
            rebuilt = fixtures.CrackService()
            try:
                rebuilt.configure_state(self.manager)
                self.assertEqual(rebuilt.snapshot.targets, self.service.snapshot.targets)
                self.assertEqual(rebuilt.snapshot.groups, self.service.snapshot.groups)
                self.assertEqual(rebuilt.snapshot.root_order, self.service.snapshot.root_order)
            finally:
                rebuilt.deleteLater()
        finally:
            page.dispose()
            page.close()
            page.deleteLater()

    def test_creation_menu_dispatch_cancel_invalid_and_late_busy(self):
        self.select("1", "2", "g")
        self.tree.selectionGroupRequested.connect(
            lambda ids: CrackPage._group_action(self.work, "from_selection", "", ids))
        before = self.service.snapshot
        for outcome in ("cancel", "invalid", "busy"):
            def respond(dialog):
                dialog.edit.setText("   " if outcome == "invalid" else "New")
                if outcome == "busy":
                    self.service.snapshot = replace(before, task_state="running")
                return dialog.Rejected if outcome == "cancel" else dialog.Accepted
            with patch.object(GroupNameDialog, "exec", respond), patch.object(self.service._state_store, "save") as save:
                self.menu("以选中的信号新建分组")
                save.assert_not_called()
            self.assertEqual(self.service.snapshot.targets, before.targets)
            self.assertEqual(self.service.snapshot.groups, before.groups)
            self.service.snapshot = before
            self.work.apply_snapshot(before)

    def test_atomic_failure_stale_ids_empty_invalid_and_busy(self):
        before = self.service.snapshot
        saved = self.service._state_store.load_state()
        for ids in ((), ("g",), ("1", "missing")):
            self.assertFalse(self.service.create_group_from_selection(ids, "New"))
        with self.assertRaises(ValueError):
            self.service.create_group_from_selection(("1",), "   ")
        with patch.object(self.service._state_store, "save", side_effect=PermissionError("read only")):
            self.assertFalse(self.service.create_group_from_selection(("1", "1", "2"), "New"))
        self.assertEqual(self.service.snapshot.targets, before.targets)
        self.assertEqual(self.service.snapshot.groups, before.groups)
        self.assertEqual(self.service._state_store.load_state(), saved)
        self.service._state_error = ""
        self.service.snapshot = replace(before, task_state="running")
        with patch.object(self.service._state_store, "save") as save:
            self.assertFalse(self.service.create_group_from_selection(("1",), "New"))
            save.assert_not_called()

    def test_busy_and_late_busy_checks_cannot_mutate(self):
        self.select("1", "2")
        before = self.service.snapshot
        def running(_menu):
            self.service.snapshot = replace(before, task_state="running")
            self.work.apply_snapshot(self.service.snapshot)
        self.menu("取消勾选选中的信号", inspect=running)
        self.assertEqual(self.service.snapshot.targets, before.targets)
        def disabled(menu):
            for text in ("取消勾选选中的信号", "勾选选中的信号", "以选中的信号新建分组", "移动到分组"):
                self.assertFalse(next(a for a in menu.actions() if a.text() == text).isEnabled())
        self.menu(inspect=disabled)

    def test_selected_check_save_failure_restores_view_and_disk(self):
        self.select("1", "2")
        before = self.service.snapshot
        saved = self.service._state_store.load_state()
        with patch.object(self.service._state_store, "save", side_effect=PermissionError("read only")):
            self.menu("取消勾选选中的信号")
        self.assertEqual(self.service.snapshot.targets, before.targets)
        self.assertEqual(self.service._state_store.load_state(), saved)
        self.assertEqual(set(self.tree.selected_target_ids()), {"1", "2"})
        self.assertEqual(self.tree._items["1"].checkState(1), Qt.Checked)

    def test_new_group_queue_membership_keeps_checks_and_rejects_mutation(self):
        from modules.crack_services.crack_service import _CrackQueueWorker
        group_id = self.service.create_group_from_selection(("0", "1", "2", "1"), "Queue")
        before = self.service.snapshot.targets
        dictionary = self.root / "words.txt"
        dictionary.write_text("fixture-password\n", encoding="ascii")
        with patch.object(_CrackQueueWorker, "start"):
            self.assertTrue(self.service.start_group_async(group_id, {"compute_mode": "cpu", "dictionaries": [
                {"path": str(dictionary), "enabled": True}]}))
        worker = self.service._worker
        try:
            self.assertEqual({t.target_id for t in worker._targets}, {"1", "2"})
            self.assertEqual(self.service.snapshot.targets, before)
            self.assertFalse(self.service.create_group_from_selection(("1",), "Busy"))
            self.tree._check_selected(False)
            self.assertEqual(self.service.snapshot.targets, before)
        finally:
            self.service._worker = None
            worker.deleteLater()

    def test_group_menu_sections_and_fold_dispatch(self):
        self.select("g")
        def inspect(menu):
            sections = [[]]
            for action in menu.actions():
                if action.isSeparator():
                    sections.append([])
                else:
                    sections[-1].append(action.text())
            self.assertEqual(sections[-3:], [["开始组内全部待跑目标"],
                ["以选中的信号新建分组", "新建分组", "重命名分组", "折叠 / 展开"],
                ["删除分组及组内目标"]])
            self.assertFalse(next(a for a in menu.actions() if a.text() == "以选中的信号新建分组").isEnabled())
        self.menu("折叠 / 展开", identity="g", inspect=inspect)
        self.assertFalse(self.tree._items["g"].isExpanded())
        self.assertFalse(next(g.expanded for g in self.service.snapshot.groups if g.group_id == "g"))

    def test_existing_action_dispatch(self):
        self.select("1", "2")
        for label, signal, expected in (
                ("清除选中信号的状态（2）", self.tree.retryRequested, ("1", "2")),
                ("清除已跑字典预设记录（2）", self.tree.clearHistoryRequested, ("1", "2")),
                ("导出包（2）…", self.tree.exportRequested, ("1", "2")),
                ("移除所有已跑出信号", self.tree.clearFinishedRequested, "cracked"),
                ("移除所有已跑完信号", self.tree.clearFinishedRequested, "exhausted"),
                ("删除选中（2）", self.tree.deleteRequested, ("1", "2"))):
            received = []
            slot = received.append
            signal.connect(slot)
            self.menu(label)
            self.assertEqual(received, [expected])
            signal.disconnect(slot)

    def test_real_name_dialog_themes_keyboard_invalid_and_accept(self):
        styles = fixtures.CapturePageStyleManager(fixtures.SimpleNamespace(scale_manager=None))
        for light in (False, True):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            dialog = GroupNameDialog("新建分组", self.work)
            try:
                dialog.show()
                self.app.processEvents()
                self.assertIsInstance(dialog, FramelessDialog)
                self.assertTrue(dialog.styleSheet())
                dialog.edit.setText("   ")
                self.assertFalse(dialog.findChild(QPushButton, "settingsPrimaryButton").isEnabled())
                QTest.keyClick(dialog.edit, Qt.Key_Return)
                self.assertNotEqual(dialog.result(), dialog.Accepted)
                self.assertTrue(dialog.isVisible())
                dialog.edit.setText("测试分组")
                QTest.keyClick(dialog.edit, Qt.Key_Return)
                self.assertEqual(dialog.result(), dialog.Accepted)
            finally:
                dialog.close()
                dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
