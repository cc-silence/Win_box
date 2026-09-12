"""未分组、顶层混排及条件勾选的本地事务与真实 Qt 回归。"""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMenu
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .crack_service import CrackService
from .models import CrackTarget, TargetGroup
from .state_store import CrackStateStore
from .target_groups import FolderIntakeJob
from modules.main_pages.packet_capture.crack.crack_work_page import CrackWorkPage
from modules.main_pages.packet_capture.crack.crack_page import CrackPage
from modules.main_pages.packet_capture.crack.ssid_dialog import SsidConfirmDialog
from modules.main_pages.packet_capture.capture_page_styles import CapturePageStyleManager
from modules.common_widgets.test_checkbox_paint import move


class UngroupedTargetsTests(unittest.TestCase):
    """只操作临时名单和合成文件，不运行计算引擎。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.service = CrackService()
        self.service.configure_state(self.manager)
        self.groups = (TargetGroup("g", "A long explicit folder name extends into signal column"),
                       TargetGroup("empty", "Empty", False))
        statuses = ("cracked", "pending", "interrupted", "failed", "exhausted", "cracked")
        self.targets = tuple(CrackTarget(target_id=str(i), hash_file=str(self.root / str(i)),
            group_id="g" if i % 2 else "", status=status, selected=i != 0, attempt=i)
            for i, status in enumerate(statuses))
        self.service._commit_structure(self.targets, self.groups, root_order=("0", "g", "2", "empty", "4"))
        self.work = CrackWorkPage(self.service)
        self.work.resize(1100, 620)
        self.work.show()
        self.app.processEvents()
        self.tree = self.work.targets

    def tearDown(self):
        self.service.snapshotChanged.disconnect(self.work.apply_snapshot)
        self.work.close()
        self.work.deleteLater()
        self.service.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def assert_view_order(self):
        roots, leaves = [], []
        for row in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(row)
            identity = item.data(0, Qt.UserRole)
            roots.append(identity)
            if identity in {g.group_id for g in self.service.snapshot.groups}:
                leaves.extend(item.child(i).data(0, Qt.UserRole) for i in range(item.childCount()))
            else:
                leaves.append(identity)
        self.assertEqual(tuple(roots), self.service.snapshot.root_order)
        self.assertEqual(leaves, [t.target_id for t in self.service.snapshot.targets])

    def test_mixed_root_order_move_out_in_and_restart(self):
        self.assert_view_order()
        self.assertIsNone(self.tree._items["0"].parent())
        node = self.tree._items["1"]
        self.service.move_targets(("1",), "", "empty")
        self.assertIs(self.tree._items["1"], node)
        self.assertEqual(self.service.snapshot.root_order, ("0", "g", "2", "1", "empty", "4"))
        self.assertIsNone(self.tree._items["1"].parent())
        self.service.move_groups(("empty",), "2")
        self.service.move_targets(("0",), "g", "3")
        self.assertIs(self.tree._items["0"].parent(), self.tree._items["g"])
        self.assert_view_order()
        rebuilt = CrackService()
        rebuilt.configure_state(self.manager)
        self.assertEqual(rebuilt.snapshot.root_order, self.service.snapshot.root_order)
        self.assertEqual(rebuilt.snapshot.targets, self.service.snapshot.targets)
        self.assertEqual(rebuilt.snapshot.groups, self.service.snapshot.groups)
        rebuilt.deleteLater()

    def test_v2_default_group_migration_preserves_ids_attempts_and_position(self):
        store = CrackStateStore(self.manager)
        records = [dict(target_id="old", group_id="default", hash_file="input", attempt=7,
                        selected=True, status="interrupted", progress={"current": 19})]
        data = dict(version=2, targets=records, groups=[dict(group_id="empty", name="Empty"),
                                                     dict(group_id="default", name="Old name")])
        store.path.write_text(json.dumps(data), encoding="utf-8")
        migrated = store.load_state()
        self.assertEqual(migrated["root_order"], ["empty", "old"])
        self.assertEqual(migrated["targets"], [dict(records[0], group_id="")])
        self.assertEqual(migrated["groups"], data["groups"][:1])
        self.assertEqual(json.loads(store.path.read_text(encoding="utf-8")), data)
        store.save(migrated["targets"], migrated["groups"], migrated["root_order"])
        self.assertEqual(store.load_state(), migrated)
        with self.assertRaises(ValueError):
            store.save(migrated["targets"], migrated["groups"], ["old", "old"])

    def test_criteria_menu_all_leaves_one_commit_busy_and_rollback(self):
        for cracked, label in ((False, "选择所有未跑出密码的信号"), (True, "选择所有已经跑出密码的信号")):
            def choose(menu, _position):
                action = next(a for a in menu.actions() if a.text() == label)
                action.trigger()
                return action
            def create_menu(parent, _light):
                menu = QMenu(parent)
                menu.exec = lambda position: choose(menu, position)
                return menu
            with patch.object(self.service._state_store, "save", wraps=self.service._state_store.save) as save:
                with patch("modules.dialog_theme.create_themed_menu", create_menu):
                    self.tree._open_menu(self.tree.visualItemRect(self.tree._items["g"]).center())
                self.assertEqual(save.call_count, 1)
            self.assertEqual({t.target_id for t in self.service.snapshot.targets if t.selected},
                             {t.target_id for t in self.targets if (t.status == "cracked") == cracked})
            self.assert_view_order()
        before = self.service.snapshot
        with patch.object(self.service, "_persist_targets", return_value=False) as save:
            self.tree._select_password_status(False)
            self.assertEqual(save.call_count, 1)
        self.assertEqual(self.service.snapshot, before)
        self.service.snapshot = replace(before, task_state="running")
        self.work.apply_snapshot(self.service.snapshot)
        with patch.object(self.service, "_persist_targets") as save:
            self.tree._select_password_status(False)
            self.assertFalse(self.service.select_password_status(False))
            save.assert_not_called()

    def test_sort_ungrouped_in_root_slots_without_moving_groups(self):
        roots = self.service.snapshot.root_order
        self.service.sort_targets(1)
        self.assertEqual([self.service.snapshot.root_order[i] for i in (1, 3)], [roots[i] for i in (1, 3)])
        statuses = [t.status for t in self.service.snapshot.targets if not t.group_id]
        self.assertEqual(statuses, sorted(statuses))
        self.service.sort_targets(4, passwords={str(self.root / "0"): "z", str(self.root / "5"): "a"})
        self.assert_view_order()

    def test_drag_top_level_and_menu_move_out_use_leaf_identity(self):
        self.tree.clearSelection()
        self.tree._items["1"].setSelected(True)
        self.assertEqual(self.tree.selected_target_ids(), ("1",))
        event = SimpleNamespace(source=lambda: self.tree, position=lambda: QPointF(10, self.tree.viewport().height() - 3),
                                setDropAction=lambda _action: None, accept=lambda: None)
        self.tree.dropEvent(event)
        self.assertIsNone(self.tree._items["1"].parent())
        self.assertEqual(self.service.snapshot.root_order[-1], "1")
        self.tree.clearSelection()
        self.tree._items["1"].setSelected(True)
        event.position = lambda: QPointF(self.tree.visualItemRect(self.tree._items["g"]).center())
        self.tree.dropEvent(event)
        self.assertIs(self.tree._items["1"].parent(), self.tree._items["g"])
        self.tree.clearSelection()
        self.tree._items["1"].setSelected(True)
        def choose(menu, _position):
            submenu = menu.findChildren(QMenu)[0]
            return next(a for a in submenu.actions() if a.text() == "未分组")
        def create_menu(parent, _light):
            menu = QMenu(parent)
            menu.exec = lambda position: choose(menu, position)
            return menu
        with patch("modules.dialog_theme.create_themed_menu", create_menu):
            self.tree._open_menu(self.tree.visualItemRect(self.tree._items["1"]).center())
        self.assertIsNone(self.tree._items["1"].parent())
        self.assert_view_order()

    def test_group_icon_sequence_column_native_span_long_name(self):
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        item = self.tree._items["g"]
        self.assertFalse(item.icon(0).isNull())
        self.assertTrue(item.icon(2).isNull())
        self.assertEqual(item.text(2), "")
        self.assertTrue(item.isFirstColumnSpanned())
        for light in (False, True):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            for width in (86, 130):
                self.tree.setColumnWidth(1, width)
                self.app.processEvents()
                rect = self.tree.visualRect(self.tree.indexFromItem(item, 0))
                long_image = self.tree.viewport().grab(rect).toImage()
                self.service.rename_group("g", "X")
                self.app.processEvents()
                short_image = self.tree.viewport().grab(rect).toImage()
                self.assertNotEqual(long_image, short_image)
                self.assertIs(self.tree.itemAt(rect.center()), item)
                self.service.rename_group("g", self.groups[0].name)
        self.assertEqual(tuple(self.tree.headerItem().text(i) for i in range(6)), self.tree.HEADERS)

    def test_ungrouped_gesture_preserves_nodes_and_single_commit(self):
        self.service.select_password_status(True)
        item = self.tree._items["2"]
        point = self.tree.checkbox_paint.indicator_rect(self.tree.indexFromItem(item, 1)).center()
        with patch.object(self.service, "_persist_targets", wraps=self.service._persist_targets) as save:
            QTest.mousePress(self.tree.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.tree.set_masked(True, True)
            self.assertIs(self.tree._items["2"], item)
            move(self.tree, point)
            QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.assertEqual(save.call_count, 1)
        self.assertTrue(next(t.selected for t in self.service.snapshot.targets if t.target_id == "2"))

    def test_invalid_intake_skips_name_confirmation_and_preserves_diagnostics(self):
        path = self.root / "invalid.cap"
        path.write_bytes(b"invalid")
        job = FolderIntakeJob("intake", ((str(path),), ""))
        job._run()
        self.assertFalse(job.error)
        entries, groups, suggestions, notes, diagnostics = job.result
        self.assertEqual(entries, ((str(path), ""),))
        reason = diagnostics[str(path)]
        self.assertTrue(reason)
        self.assertIsNone(suggestions[str(path)])
        prepared = (*job.result, {})
        page = SimpleNamespace(service=self.service)
        with patch("modules.main_pages.packet_capture.crack.ssid_dialog.SsidConfirmDialog") as factory:
            with patch.object(self.service, "finish_import_preparation") as finish:
                CrackPage._import_prepared(page, prepared)
            factory.assert_not_called()
            finish.assert_called_once_with(prepared, {}, True)

    def test_name_confirmation_validates_inline_and_distinguishes_cancel(self):
        path = str(self.root / "untrusted-name.cap")
        reason = "SSID unknown; enter the confirmed name."
        dialog = SsidConfirmDialog((path,), diagnostics={path: reason})
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        accepted, rejected = [], []
        dialog.accepted.connect(lambda: accepted.append(True))
        dialog.rejected.connect(lambda: rejected.append(True))
        self.assertIn(reason, [label.text() for label in dialog.findChildren(QLabel)])
        for value in ("", "__hidden__", "x" * 33, "\u4e2d" * 11):
            dialog.edits[path].setText(value)
            dialog.ok_button.click()
            self.assertTrue(dialog.isVisible())
            self.assertFalse(accepted)
            self.assertFalse(rejected)
            self.assertIn("SSID", dialog.validation_labels[path].text())
        dialog.edits[path].setText(" confirmed name ")
        dialog.ok_button.click()
        self.assertEqual(accepted, [True])
        self.assertEqual(dialog.ssid_map(), {path: " confirmed name "})
        self.assertFalse(rejected)
        dialog.show()
        dialog.cancel_button.click()
        self.assertEqual(rejected, [True])
        prepared = (((path, ""),), (), {path: ""}, (), {path: reason}, {})
        page = SimpleNamespace(service=self.service)
        with patch("modules.main_pages.packet_capture.crack.ssid_dialog.SsidConfirmDialog") as factory:
            instance = factory.return_value
            instance.Accepted = 1
            instance.ssid_map.return_value = {path: "confirmed"}
            for result in (0, 1):
                instance.exec.return_value = result
                with patch.object(self.service, "finish_import_preparation") as finish:
                    CrackPage._import_prepared(page, prepared)
                    finish.assert_called_once_with(prepared, {path: "confirmed"} if result else {}, bool(result))
                self.assertEqual(factory.call_args.kwargs["diagnostics"], {path: reason})

    def test_single_network_import_is_ungrouped_and_empty_folder_persists(self):
        from .background_job import CrackBackgroundJob
        from .hash_import import import_handshake_files
        source = self.root / "single.22000"
        source.write_text("WPA*01*" + "11" * 16 + "*001122334455*66778899aabb*416c706861***\n", encoding="ascii")
        targets, notes = import_handshake_files((str(source),), self.root / "work", "")
        self.assertEqual(len(targets), 1, notes)
        job = CrackBackgroundJob("import", ())
        job.result = targets, notes
        self.service._background_job = job
        self.service._on_background_done(job)
        imported = next(t for t in self.service.snapshot.targets if t.source == str(source))
        self.assertEqual(imported.group_id, "")
        self.assertIsNone(self.tree._items[imported.target_id].parent())
        self.assertEqual(self.service.snapshot.groups, self.groups)
        folder = self.root / "empty-folder"
        folder.mkdir()
        intake = FolderIntakeJob("intake", ((str(folder),), ""))
        intake._run()
        prepared = (*intake.result, {})
        self.service._pending_import = prepared
        with patch.object(self.service, "_start_background", return_value=True):
            self.assertTrue(self.service.finish_import_preparation(prepared))
        job = CrackBackgroundJob("import", ())
        job.result = (), ()
        self.service._background_job = job
        self.service._on_background_done(job)
        group = next(g for g in self.service.snapshot.groups if g.name == "empty-folder")
        self.assertEqual(self.tree._items[group.group_id].childCount(), 0)
        self.assertIn(group.group_id, self.service._state_store.load_state()["root_order"])

    def test_root_order_failure_rolls_back_view_and_disk(self):
        before = self.service.snapshot
        raw = self.service._state_store.path.read_bytes()
        node = self.tree._items["1"]
        with patch.object(Path, "replace", side_effect=PermissionError("fixture")):
            self.assertFalse(self.service.move_targets(("1",), "", "0"))
        self.assertEqual(self.service.snapshot.root_order, before.root_order)
        self.assertEqual(self.service.snapshot.targets, before.targets)
        self.assertEqual(self.service._state_store.path.read_bytes(), raw)
        self.assertIs(self.tree._items["1"], node)
        self.assertIs(node.parent(), self.tree._items["g"])
        self.assert_view_order()


if __name__ == "__main__":
    unittest.main()
