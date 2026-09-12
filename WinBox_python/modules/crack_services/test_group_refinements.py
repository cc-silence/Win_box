"""分组续接边界：根拖放、版本身份、主题几何及运行中保护。"""

import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from . import test_ungrouped_targets as fixtures
from .models import CrackProgress, TargetGroup
from .state_store import CrackStateStore
from PySide6.QtCore import QItemSelectionModel, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QStyle, QStyleOptionViewItem


class GroupRefinementsTests(unittest.TestCase):
    """复用临时存储与真实工作页夹具，不运行外部计算或电源操作。"""

    setUpClass = classmethod(fixtures.UngroupedTargetsTests.setUpClass.__func__)
    setUp = fixtures.UngroupedTargetsTests.setUp
    tearDown = fixtures.UngroupedTargetsTests.tearDown
    assert_view_order = fixtures.UngroupedTargetsTests.assert_view_order

    def test_leaf_drop_folder_edges_and_center_keep_visible_queue_order(self):
        for position, expected_roots, expected_group in (
                (QAbstractItemView.AboveItem, ("0", "1", "g", "2", "empty", "4"), ""),
                (QAbstractItemView.BelowItem, ("0", "g", "1", "2", "empty", "4"), ""),
                (QAbstractItemView.OnItem, ("0", "g", "2", "empty", "4"), "g")):
            with self.subTest(position=position):
                self.service._commit_structure(self.targets, self.groups, root_order=("0", "g", "2", "empty", "4"))
                node = self.tree._items["1"]
                self.tree.setCurrentItem(self.tree._items["0"], 3, QItemSelectionModel.NoUpdate)
                self.tree.clearSelection()
                node.setSelected(True)
                rect = self.tree.visualItemRect(self.tree._items["g"])
                point = rect.center()
                if position == QAbstractItemView.AboveItem:
                    point.setY(rect.top())
                elif position == QAbstractItemView.BelowItem:
                    point.setY(rect.bottom())
                event = SimpleNamespace(source=lambda: self.tree,
                    position=lambda: QPointF(point),
                    setDropAction=lambda _action: None, accept=lambda: None)
                self.tree.dropEvent(event)
                self.assertEqual(self.service.snapshot.root_order, expected_roots)
                self.assertEqual(next(t.group_id for t in self.service.snapshot.targets if t.target_id == "1"), expected_group)
                self.assertIs(self.tree._items["1"], node)
                self.assertEqual(self.tree.selected_target_ids(), ("1",))
                self.assertIs(self.tree.currentItem(), self.tree._items["0"])
                self.assertEqual(self.tree.currentColumn(), 3)
                self.assert_view_order()

    def test_checkbox_gesture_blocks_sort_drag_and_menu_until_one_commit(self):
        node = self.tree._items["2"]
        point = self.tree.checkbox_paint.indicator_rect(self.tree.indexFromItem(node, 1)).center()
        before = self.service.snapshot
        rejected = []
        with patch.object(self.service, "_persist_targets", wraps=self.service._persist_targets) as persist:
            QTest.mousePress(self.tree.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.assertTrue(self.tree.checkbox_paint.active)
            self.tree._sort_clicked(4)
            self.tree.dropEvent(SimpleNamespace(ignore=lambda: rejected.append(True)))
            with patch("modules.dialog_theme.create_themed_menu") as menu:
                self.tree._open_menu(point)
                menu.assert_not_called()
            self.assertEqual(self.service.snapshot, before)
            persist.assert_not_called()
            QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.assertEqual(persist.call_count, 1)
        self.assertEqual(rejected, [True])
        self.assertIs(self.tree._items["2"], node)
        self.assert_view_order()

    def test_modern_default_identity_and_names_are_ordinary_explicit_groups(self):
        store = CrackStateStore(self.manager)
        target = dict(target_id="leaf", group_id="default", hash_file="fixture", attempt=9)
        group = dict(group_id="default", name="default", expanded=False)
        store.save([target], [group], ["default"])
        saved = store.load_state()
        self.assertEqual(saved["grouping_version"], 2)
        self.assertEqual(saved["targets"], [target])
        self.assertEqual(saved["groups"], [group])
        self.assertEqual(saved["root_order"], ["default"])
        self.assertTrue(self.service._commit_structure(
            [replace(self.targets[0], group_id="default")], [TargetGroup("default", "default")]))
        self.assertTrue(self.service.delete_group("default"))
        self.assertEqual(self.service.snapshot.targets, ())
        self.assertEqual(self.service.snapshot.groups, ())

    def test_old_default_migration_expands_in_place_and_preserves_member_order(self):
        store = CrackStateStore(self.manager)
        data = dict(version=2, groups=[dict(group_id="g", name="default"), dict(group_id="default", name="Old")],
            targets=[dict(target_id=name, group_id=group, hash_file=name, attempt=7)
                     for name, group in (("b", "default"), ("a", "default"), ("inside", "g"))],
            root_order=["g", "default"])
        store.path.write_text(json.dumps(data), encoding="utf-8")
        migrated = store.load_state()
        self.assertEqual(migrated["root_order"], ["g", "b", "a"])
        self.assertEqual(migrated["groups"], data["groups"][:1])
        self.assertEqual([t["target_id"] for t in migrated["targets"]], ["b", "a", "inside"])
        self.assertEqual(migrated["grouping_version"], 2)
        self.assertEqual(json.loads(store.path.read_text(encoding="utf-8")), data)
        data["grouping_version"] = 99
        store.path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            store.load_state()

    def test_all_structural_transactions_refuse_each_active_state(self):
        for state in ("starting", "running", "paused", "stopping"):
            self.service.snapshot = replace(self.service.snapshot, task_state=state, current_index=2)
            self.work.apply_snapshot(self.service.snapshot)
            before = self.service.snapshot
            with patch.object(self.service, "_persist_targets") as persist:
                self.assertFalse(self.service.add_group("Blocked"))
                self.assertFalse(self.service.rename_group("g", "Blocked"))
                self.assertFalse(self.service.delete_group("g"))
                self.assertFalse(self.service.move_groups(("g",), "0"))
                self.assertFalse(self.service.move_targets(("1",), "", "0"))
                self.assertFalse(self.service.set_group_selected("g", False))
                self.assertFalse(self.service.select_password_status(True))
                self.assertFalse(self.service.sort_targets(1))
                self.assertFalse(self.service.sort_targets(4))
                self.tree._sort_clicked(1)
                persist.assert_not_called()
            self.assertEqual(self.service.snapshot, before)
            self.assert_view_order()

    def test_invalid_group_start_never_falls_back_to_root_targets(self):
        with patch.object(self.service, "start_async") as start:
            self.assertFalse(self.service.start_group_async("", {}))
            self.assertFalse(self.service.start_group_async("missing", {}))
            start.assert_not_called()
            self.service.start_group_async("g", {})
            self.assertEqual(start.call_args.kwargs["target_ids"], ("1", "3", "5"))

    def test_group_queue_with_explicit_presets_keeps_full_snapshot_indexes(self):
        from .crack_service import _CrackQueueWorker
        dictionary = self.root / "words.txt"
        dictionary.write_text("fixture-password\n", encoding="utf-8")
        settings = dict(compute_mode="cpu", dictionary_presets=[dict(id="one", name="One",
            dictionaries=[dict(path=str(dictionary), enabled=True)])], selected_dictionary_presets=["one"])
        before = tuple(t.selected for t in self.service.snapshot.targets)
        with patch.object(_CrackQueueWorker, "start"):
            self.assertTrue(self.service.start_group_async("g", settings))
        worker = self.service._worker
        try:
            self.assertEqual(worker._indexes, [1, 2])
            self.assertEqual([t.target_id for t in worker._targets], ["1", "3"])
            self.assertEqual(tuple(t.selected for t in self.service.snapshot.targets), before)
        finally:
            self.service._worker = None
            worker.deleteLater()

    def test_group_span_checkbox_geometry_matches_shared_hit_test(self):
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        group = self.tree._items["g"]
        for light in (False, True):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            for width in (86, 130, 190):
                self.tree.setColumnWidth(1, width)
                self.app.processEvents()
                index = self.tree.indexFromItem(group, 0)
                option = QStyleOptionViewItem()
                self.tree.initViewItemOption(option)
                self.tree.itemDelegate().initStyleOption(option, index)
                option.rect = self.tree.visualRect(index)
                painted = self.tree.style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, option, self.tree)
                hit = self.tree.checkbox_paint.indicator_rect(index)
                self.assertEqual(painted, hit)
                self.assertEqual(self.tree.indexAt(hit.center()), index)
                before = all(t.selected for t in self.service.snapshot.targets if t.group_id == "g")
                with patch.object(self.service, "_persist_targets", wraps=self.service._persist_targets) as persist:
                    QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, Qt.NoModifier, hit.center())
                    self.assertEqual(persist.call_count, 1)
                self.assertEqual(all(t.selected for t in self.service.snapshot.targets if t.group_id == "g"), not before)
                self.assertFalse(group.icon(0).isNull())
                self.assertTrue(group.icon(2).isNull())

    def test_candidate_progress_keeps_node_and_restores_idle_paint(self):
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        before = self.service.snapshot
        node = self.tree._items["1"]
        for light in (False, True):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            self.tree.clearSelection()
            self.app.processEvents()
            idle = self.tree.viewport().grab().toImage()
            active = replace(before, task_state="running", current_index=1,
                targets=tuple(replace(t, status="running") if t.target_id == "1" else t for t in before.targets),
                progress=CrackProgress(guess="candidate fixture"))
            self.service.snapshot = active
            self.work.apply_snapshot(active)
            self.app.processEvents()
            self.assertIs(self.tree._items["1"], node)
            self.assertEqual(self.work.guess_label.text(), "candidate fixture")
            self.assertNotEqual(self.tree.viewport().grab().toImage(), idle)
            self.service.snapshot = before
            self.work.apply_snapshot(before)
            self.app.processEvents()
            self.assertIs(self.tree._items["1"], node)
            self.assertEqual(self.tree.viewport().grab().toImage(), idle)


if __name__ == "__main__":
    unittest.main()
