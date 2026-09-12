"""分组纵向回归：临时状态、后台导入及真实树控件，不启动计算引擎。"""

import json
import os
import struct
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QMimeData, QUrl, QPointF
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .crack_service import CrackService, _CrackQueueWorker
from .models import CrackTarget, TargetGroup
from .state_store import CrackStateStore
from .hash_import import import_handshake_files
from .target_groups import FolderIntakeJob


class TargetGroupsTests(unittest.TestCase):
    """验证所有操作保持身份与来源，失败不发布半个事务。"""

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
        self.group = self.service.add_group("Folder")
        self.other = self.service.add_group("Other")
        self.targets = tuple(CrackTarget(hash_file=str(self.root / name), source=str(self.root / "source"),
                            target_id=name, group_id=group, selected=selected, status=status)
                             for name, group, selected, status in (
                                 ("outside", "", True, "pending"),
                                 ("a", self.group, False, "failed"),
                                 ("b", self.group, True, "cracked"),
                                 ("c", self.group, False, "pending"),
                                 ("d", self.other, True, "pending")))
        self.service._commit_structure(targets=self.targets, root_order=())

    def tearDown(self):
        self.service.deleteLater()
        self.app.processEvents()

    def test_migration_order_empty_groups_and_source_of_truth(self):
        store = CrackStateStore(self.manager)
        store.path.write_text(json.dumps({"version": 1, "targets": [
            {"hash_file": str(self.root / name), "attempt": 3} for name in ("z", "a")]}), encoding="utf-8")
        migrated = store.load_state()
        self.assertEqual([Path(t["hash_file"]).name for t in migrated["targets"]], ["z", "a"])
        self.assertEqual({t["group_id"] for t in migrated["targets"]}, {""})
        self.assertEqual(len({t["target_id"] for t in migrated["targets"]}), 2)
        migrated["groups"].append({"group_id": "empty", "name": "Empty", "expanded": False})
        migrated["root_order"].append("empty")
        store.save(migrated["targets"], migrated["groups"], migrated["root_order"])
        self.assertEqual(store.load_state(), migrated)
        store.save([], migrated["groups"])
        with patch.object(self.manager, "load", side_effect=AssertionError("legacy must not override state")):
            self.assertEqual(store.load(), [])

    def test_move_rename_and_persist_keep_attempt_identity(self):
        before = {t.target_id: (t.hash_file, t.source, t.attempt) for t in self.targets}
        self.assertTrue(self.service.move_targets(("c",), self.other, "d"))
        self.assertTrue(self.service.move_groups((self.other,), self.group))
        self.assertTrue(self.service.rename_group(self.other, "Renamed"))
        self.assertEqual([t.target_id for t in self.service.snapshot.targets], ["outside", "c", "d", "a", "b"])
        self.assertEqual(before, {t.target_id: (t.hash_file, t.source, t.attempt) for t in self.service.snapshot.targets})
        rebuilt = CrackService()
        rebuilt.configure_state(self.manager)
        self.assertEqual(rebuilt.snapshot.targets, self.service.snapshot.targets)
        self.assertEqual(rebuilt.snapshot.groups, self.service.snapshot.groups)
        rebuilt.deleteLater()

    def test_atomic_failure_keeps_disk_and_memory_order(self):
        original = self.service.snapshot
        path = self.service._state_store.path
        raw = path.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("fixture")):
            self.assertFalse(self.service.move_groups((self.other,), self.group))
        self.assertEqual(self.service.snapshot.targets, original.targets)
        self.assertEqual(self.service.snapshot.groups, original.groups)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_sort_only_inside_groups_stable_missing_password_last(self):
        changed = tuple(replace(t, status="cracked") if t.target_id == "c" else t for t in self.targets)
        self.service._commit_structure(targets=changed)
        groups = self.service.snapshot.groups
        secrets = {str(self.root / "b"): "z-secret", str(self.root / "c"): "a-secret"}
        self.assertTrue(self.service.sort_targets(4, False, secrets))
        self.assertEqual([t.target_id for t in self.service.snapshot.targets], ["outside", "c", "b", "a", "d"])
        self.assertTrue(self.service.sort_targets(4, True, secrets))
        self.assertEqual([t.target_id for t in self.service.snapshot.targets], ["outside", "b", "c", "a", "d"])
        secrets[str(self.root / "c")] = "z-secret"
        self.service.sort_targets(4, False, secrets)
        self.assertEqual([t.target_id for t in self.service.snapshot.targets][1:3], ["b", "c"])
        self.service.sort_targets(1, False)
        self.service.sort_targets(1, True)
        self.assertEqual(self.service.snapshot.groups, groups)
        self.assertNotIn("secret", self.service._state_store.path.read_text(encoding="utf-8"))

    def test_run_group_subset_uses_full_snapshot_indexes_and_preserves_checks(self):
        dictionary = self.root / "words.txt"
        dictionary.write_text("fixture-password\n", encoding="ascii")
        checks = [t.selected for t in self.service.snapshot.targets]
        with patch.object(_CrackQueueWorker, "start"):
            self.assertTrue(self.service.start_group_async(self.group, {"compute_mode": "cpu", "dictionaries": [
                {"path": str(dictionary), "enabled": True}]}))
        worker = self.service._worker
        self.assertEqual(worker._indexes, [1, 3])
        self.assertEqual([t.target_id for t in worker._targets], ["a", "c"])
        self.assertEqual([t.selected for t in self.service.snapshot.targets], checks)
        self.service._worker = None
        worker.deleteLater()

    def test_busy_freezes_structure_but_fold_keeps_current_index(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="running", current_index=3)
        before = self.service.snapshot.targets
        self.assertFalse(self.service.move_targets(("a",), self.other))
        self.assertFalse(self.service.move_groups((self.other,), self.group))
        self.assertFalse(self.service.delete_group(self.group))
        self.assertFalse(self.service.sort_targets(1))
        self.assertFalse(self.service.rename_group(self.group, "Busy"))
        self.assertTrue(self.service.set_group_expanded(self.group, False))
        self.assertEqual(self.service.snapshot.targets, before)
        self.assertEqual(self.service.snapshot.current_index, 3)

    def test_delete_removes_group_and_targets_only_not_any_files(self):
        for name in ("source", "a", "result", "checkpoint"):
            (self.root / name).write_bytes(b"keep")
        self.assertTrue(self.service.delete_group(self.group))
        self.assertNotIn(self.group, [g.group_id for g in self.service.snapshot.groups])
        self.assertEqual([t.target_id for t in self.service.snapshot.targets], ["outside", "d"])
        for name in ("source", "a", "result", "checkpoint"):
            self.assertEqual((self.root / name).read_bytes(), b"keep")

    def test_ungrouped_and_empty_group_survive_restart(self):
        self.assertFalse(self.service.delete_group("default"))
        self.assertNotIn("default", [g.group_id for g in self.service.snapshot.groups])
        empty = self.service.add_group("Empty")
        rebuilt = CrackService()
        rebuilt.configure_state(self.manager)
        self.assertIn(empty, [g.group_id for g in rebuilt.snapshot.groups])
        self.assertIn("outside", [t.target_id for t in rebuilt.snapshot.targets])
        rebuilt.deleteLater()

    def test_multinetwork_pcapng_and_numeric_suffix_use_shared_converter(self):
        from .test_input_regressions import synthetic_capture, ng_block
        _pcap, frames, _ssid, _password = synthetic_capture()
        original = bytes.fromhex("021122334455")
        second = bytes.fromhex("021122334456")
        packets = []
        for ap, ssid in ((original, b"Alpha"), (second, b"Beta")):
            beacon = b"\x80\x00\x00\x00" + b"\xff" * 6 + ap + ap + bytes(2) + bytes(8) + b"\x64\x00\x01\x00"
            packets.append(beacon + bytes((0, len(ssid))) + ssid)
            packets.extend(frame.replace(original, ap) for frame in frames)
        blob = ng_block(0x0a0d0d0a, struct.pack("<IHHq", 0x1a2b3c4d, 1, 0, -1))
        blob += ng_block(1, struct.pack("<HHI", 105, 0, 65535))
        for frame in packets:
            blob += ng_block(6, struct.pack("<IIIII", 0, 0, 0, len(frame), len(frame)) + frame)
        for suffix in (".pcapng", ".pcapng-123"):
            source = self.root / ("networks" + suffix)
            source.write_bytes(blob)
            targets, notes = import_handshake_files((str(source),), self.root / ("work" + suffix), "")
            self.assertEqual({t.ssid for t in targets}, {"Alpha", "Beta"}, notes)
            self.assertEqual(len({t.target_id for t in targets}), 2)
            self.assertEqual({t.source for t in targets}, {str(source)})
            self.assertEqual(source.read_bytes(), blob)

    def test_multirecord_import_autogroup_and_folder_mapping(self):
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        source = self.root / "multiple.hc22000"
        source.write_text("\n".join("WPA*01*" + "11" * 16 + "*0011223344" + ap + "*66778899aabb*" + ssid + "***"
                                    for ap, ssid in (("55", "416c706861"), ("56", "42657461"))) + "\n", encoding="ascii")
        targets, notes = import_handshake_files((str(source),), self.root / "work", "")
        self.assertEqual(len(targets), 2, notes)
        from .background_job import CrackBackgroundJob
        job = CrackBackgroundJob("import", ())
        job.result = targets, notes
        self.service._background_job = job
        self.service._on_background_done(job)
        imported = self.service.snapshot.targets[-2:]
        self.assertEqual(imported[0].group_id, imported[1].group_id)
        self.assertEqual(next(g.name for g in self.service.snapshot.groups if g.group_id == imported[0].group_id), "multiple")
        self.assertEqual({t.source for t in imported}, {str(source)})
        folder = self.root / "FolderInput"
        (folder / "nested").mkdir(parents=True)
        (folder / "nested" / "copy.22000").write_bytes(source.read_bytes())
        scan = FolderIntakeJob("intake", ((str(folder),), ""))
        scan._run()
        self.assertFalse(scan.error)
        entries, groups, _suggestions, _notes, _diagnostics = scan.result
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].name, "FolderInput")
        self.assertEqual(entries[0][1], groups[0].group_id)
        self.assertTrue(self.service.prepare_import_async((str(folder),), {}))
        self.service.importPrepared.connect(lambda prepared: self.service.finish_import_preparation(prepared))
        deadline = time.monotonic() + 10
        while self.service.is_busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertFalse(self.service.is_busy)
        self.assertEqual(self.service.snapshot.targets[-2:], imported)
        folder_group = next(g for g in self.service.snapshot.groups if g.name == "FolderInput")
        self.assertFalse(any(t.group_id == folder_group.group_id for t in self.service.snapshot.targets))

    def test_tree_ids_tristate_fold_sort_copy_drop_and_history(self):
        from modules.main_pages.packet_capture.crack.crack_work_page import CrackWorkPage
        work = CrackWorkPage(self.service)
        tree = work.targets
        self.assertEqual(tree.topLevelItemCount(), 3)
        self.assertEqual(tree._items[self.group].checkState(0), Qt.PartiallyChecked)
        tree._items[self.group].setCheckState(0, Qt.Checked)
        self.assertTrue(all(t.selected for t in self.service.snapshot.targets if t.group_id == self.group))
        tree.setCurrentItem(tree._items["a"])
        self.assertEqual(work._display_hash, str(self.root / "a"))
        tree._items[self.group].setExpanded(False)
        self.assertFalse(self.service.snapshot.groups[0].expanded)
        tree._sort_clicked(1)
        self.assertEqual(tree.topLevelItem(1).data(0, Qt.UserRole), self.group)
        self.service.snapshot = replace(self.service.snapshot, targets=tuple(replace(t, status="exhausted") if t.target_id == "a" else t
                                                                          for t in self.service.snapshot.targets))
        work.apply_snapshot(self.service.snapshot)
        self.assertEqual(tree._items["a"].text(4), "未找到密码")
        QApplication.clipboard().setText("unchanged")
        tree._copy_password_on_click(tree._items["a"], 4)
        self.assertEqual(QApplication.clipboard().text(), "unchanged")
        tree.set_masked(True, True)
        dropped = []
        tree.filesDropped.connect(dropped.append)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.root)), QUrl.fromLocalFile(str(self.root / "capture.pcapng-12"))])
        event = QDropEvent(QPointF(1, 1), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        tree.dropEvent(event)
        self.assertEqual(len(dropped), 1)
        self.service.snapshot = replace(self.service.snapshot, task_state="running", current_index=1)
        work.apply_snapshot(self.service.snapshot)
        tree.dropEvent(event)
        self.assertEqual(len(dropped), 1)
        before = self.service.snapshot.targets
        tree._sort_clicked(4)
        self.assertEqual(self.service.snapshot.targets, before)
        self.service.snapshotChanged.disconnect(work.apply_snapshot)
        work.close()
        work.deleteLater()

    def test_internal_drop_moves_targets_without_nested_groups(self):
        from modules.main_pages.packet_capture.crack.crack_work_page import CrackWorkPage
        work = CrackWorkPage(self.service)
        work.resize(1000, 600)
        work.show()
        self.app.processEvents()
        tree = work.targets
        tree._items["a"].setSelected(True)

        class InternalDrop(QDropEvent):
            def source(self):
                return tree

        position = tree.visualItemRect(tree._items[self.other]).center()
        event = InternalDrop(QPointF(position), Qt.MoveAction, QMimeData(), Qt.LeftButton, Qt.NoModifier)
        tree.dropEvent(event)
        self.assertEqual(next(t.group_id for t in self.service.snapshot.targets if t.target_id == "a"), self.other)
        tree.clearSelection()
        tree._items[self.other].setSelected(True)
        position = tree.visualItemRect(tree._items[self.group]).center()
        event = InternalDrop(QPointF(position), Qt.MoveAction, QMimeData(), Qt.LeftButton, Qt.NoModifier)
        tree.dropEvent(event)
        self.assertEqual([g.group_id for g in self.service.snapshot.groups], [self.other, self.group])
        self.assertTrue(all(tree.topLevelItem(i).parent() is None for i in range(tree.topLevelItemCount())))
        self.service.snapshotChanged.disconnect(work.apply_snapshot)
        work.close()
        work.deleteLater()

    def test_folder_names_collision_and_cancel(self):
        folders = [self.root / parent / "Same" for parent in ("one", "two")]
        for folder in folders:
            folder.mkdir(parents=True)
        scan = FolderIntakeJob("intake", (tuple(map(str, folders)), ""))
        scan._run()
        self.assertFalse(scan.error)
        self.assertEqual(len({g.group_id for g in scan.result[1]}), 2)
        prepared = (*scan.result, {})
        self.service._pending_import = prepared
        with patch.object(self.service, "import_files_async", return_value=True):
            self.assertTrue(self.service.finish_import_preparation(prepared))
        self.assertEqual([g.name for g in self.service._import_groups[-2:]], ["Same", "Same (2)"])
        before = self.service.snapshot
        self.service._pending_import = prepared
        self.assertFalse(self.service.finish_import_preparation(prepared, accepted=False))
        self.assertEqual(self.service.snapshot.groups, before.groups)
        scan = FolderIntakeJob("intake", ((str(folders[0]),), ""))
        scan.cancel.set()
        scan._run()
        self.assertIn("InterruptedError", scan.error)

    def test_group_menu_name_dialog_and_explicit_run_wiring(self):
        from modules.main_pages.packet_capture.crack.crack_page import CrackPage
        from modules.main_pages.packet_capture.crack.group_dialog import GroupNameDialog
        from PySide6.QtWidgets import QPushButton
        dialog = GroupNameDialog("Folder")
        dialog.edit.setText(" ")
        self.assertFalse(dialog.findChild(QPushButton, "settingsPrimaryButton").isEnabled())
        dialog.close()
        dialog.deleteLater()
        page = CrackPage(self.service, {})
        with patch.object(self.service, "start_group_async", return_value=True) as start:
            page._group_action("start", self.group)
            self.assertEqual(start.call_args.args[0], self.group)
        with patch("modules.main_pages.packet_capture.crack.group_dialog.GroupNameDialog") as factory:
            factory.return_value.exec.return_value = factory.return_value.Accepted
            factory.return_value.edit.text.return_value = "Renamed"
            page._group_action("rename", self.group)
        self.assertEqual(self.service.snapshot.groups[0].name, "Renamed")
        with patch("modules.common_widgets.common_dialogs.ConfirmDialog") as confirm:
            confirm.return_value.exec.return_value = confirm.Accepted
            page._group_action("delete", self.group)
        self.assertNotIn(self.group, [g.group_id for g in self.service.snapshot.groups])
        page.dispose()
        page.close()
        page.deleteLater()


if __name__ == "__main__":
    unittest.main()
