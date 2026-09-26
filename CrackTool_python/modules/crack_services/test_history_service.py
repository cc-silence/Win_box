"""History durability and duplicate checks with synthetic input only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QObject, QCoreApplication, QEvent
from .history_service import CrackHistoryService
from .crack_service import CrackService
from .models import CrackTarget, TargetGroup
from .state_store import CrackStateStore
from .hash_import import import_handshake_files
from .test_import_duplicates import record
from modules.config_services.capture_settings_manager import CaptureSettingsManager


class HistoryServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = QObject()
        self.temp = tempfile.TemporaryDirectory(prefix="crack-history-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.primary = self.root / "user/crack_state.json"
        self.mirror = self.root / "mirror/crack_state.json"
        self.manager = SimpleNamespace(crack_state_paths=lambda: (self.primary, self.mirror),
                                       load=lambda: {"crack": {}})
        self.history = CrackHistoryService(self.owner)
        self.history.configure(self.manager)
        self.target = CrackTarget(target_id="one", hash_file=str(self.root / "input.22000"),
            source=str(self.root / "original.cap"), ssid="Network", ssid_hex=b"Network".hex(),
            bssid="A4:11:22:33:44:55", status="exhausted", completed_preset_ids=("p1",))

    def tearDown(self):
        for service in self.owner.findChildren(CrackService):
            service.shutdown()
        self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def reload(self):
        history = CrackHistoryService(self.owner)
        history.configure(self.manager)
        self.assertFalse(history.error, history.error)
        return history

    def save(self, target=None, group=None, password=""):
        return self.history.record_completed(target or self.target, group, password, False, {"p1": "Original"})

    def test_only_terminal_records_and_no_backfill(self):
        data = asdict(self.target)
        data["completed_preset_ids"] = list(self.target.completed_preset_ids)
        CrackStateStore(self.manager).save([data], [])
        self.assertEqual(self.reload().records, ())
        for state in ("pending", "running", "waiting", "failed", "interrupted"):
            self.save(replace(self.target, status=state))
        self.assertEqual(self.history.records, ())
        self.save()
        self.assertEqual(len(self.reload().records), 1)

    def test_password_and_group_snapshot_survive_restart(self):
        grouped = replace(self.target, group_id="folder", status="cracked", found_dictionary="tiny.txt")
        self.save(grouped, TargetGroup("folder", "Original folder"), "pass	word")
        saved = self.reload()
        self.assertEqual(saved.groups[0].name, "Original folder")
        self.assertEqual(saved.records[0]["final_password"], "pass	word")
        self.assertEqual(saved.records[0]["completed_preset_names"], ["Original"])
        self.assertEqual(saved.records[0]["found_dictionary"], "tiny.txt")
        renamed = replace(grouped, target_id="two", bssid="A4:11:22:33:44:56")
        self.save(renamed, TargetGroup("folder", "Renamed folder"), "new password")
        self.assertEqual([g.name for g in self.reload().groups], ["Original folder", "Renamed folder"])

    def test_network_identity_not_filename_and_cracked_not_downgraded(self):
        self.save(replace(self.target, status="cracked"), password="found")
        self.save(replace(self.target, target_id="other", hash_file=str(self.root / "moved.22000")))
        self.assertEqual(len(self.history.records), 1)
        self.assertEqual(self.history.records[0]["status"], "cracked")
        self.assertEqual(self.history.records[0]["final_password"], "found")

    def test_delete_folder_clear_and_no_file_removal(self):
        source = Path(self.target.source)
        source.write_bytes(b"original")
        for suffix in ("55", "56"):
            self.save(replace(self.target, bssid="A4:11:22:33:44:" + suffix, group_id="folder"),
                      TargetGroup("folder", "Folder"))
        self.save(replace(self.target, bssid="A4:11:22:33:44:57"))
        group_id = self.history.groups[0].group_id
        self.history.delete(group_ids=(group_id,))
        self.assertEqual(len(self.reload().records), 1)
        self.assertEqual(source.read_bytes(), b"original")
        self.history.delete(clear=True)
        self.assertEqual(self.reload().records, ())
        self.assertEqual(source.read_bytes(), b"original")

    def test_failed_save_keeps_memory_and_disk_snapshot(self):
        self.save()
        before = self.history.records
        with patch.object(self.history.store, "save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.history.delete(clear=True)
        self.assertEqual(self.history.records, before)
        self.assertEqual(self.reload().records, before)

    def test_damaged_primary_uses_mirror_without_erasing_records(self):
        self.save()
        path = self.history.store.path
        path.write_bytes(b'{"broken":')
        self.assertEqual(len(self.reload().records), 1)

    def test_all_damaged_copies_block_import_and_preserve_files(self):
        self.save()
        paths = tuple(self.root.rglob("crack_history*.json")) + tuple(
            path for archive in self.history.store._archives for path in archive.root.rglob("*.json"))
        for path in paths:
            path.write_bytes(b"broken")
        history = CrackHistoryService(self.owner)
        history.configure(self.manager)
        self.assertTrue(history.error)
        with self.assertRaises(ValueError):
            history.record_completed(self.target, None, "", False, {})
        self.assertTrue(all(path.read_bytes() == b"broken" for path in paths))
        service = CrackService(self.owner)
        service.history = history
        self.assertFalse(service.prepare_import_async([], {}))
        service.shutdown()

    def test_history_duplicate_skipped_then_deletion_allows_import(self):
        self.save()
        source = self.root / "renamed.hc22000"
        source.write_text(record(), encoding="ascii")
        result = import_handshake_files([source], self.root / "import-one", "",
                                        history_identities=self.history.identities)
        self.assertEqual((len(result.targets), result.skipped), (0, 1))
        self.assertTrue(any("跑包记录" in note for note in result.notes))
        self.history.delete(clear=True)
        result = import_handshake_files([source], self.root / "import-two", "",
                                        history_identities=self.history.identities)
        self.assertEqual((len(result.targets), result.skipped), (1, 0))

    def test_service_completion_boundary(self):
        manager = CaptureSettingsManager(self.root / "integration/settings.json")
        service = CrackService(self.owner)
        service.configure_state(manager)
        service._last_options = {"auto_open_dir": False, "output_dir": str(self.root)}
        try:
            for payload, expected in (({"cancelled": True}, 0), ({"error": "synthetic"}, 0),
                                      ({"incomplete": True}, 0), ({"worked": True}, 1),
                                      ({"cracked": True, "password": "found", "found_dictionary": "tiny.txt"}, 1)):
                target = replace(self.target, status="running")
                service.snapshot = replace(service.snapshot, targets=(target,), groups=(),
                                           root_order=(target.target_id,), task_state="running")
                with patch.object(service, "_write_password_file", return_value=str(self.root / "result.txt")):
                    service._on_target_done(dict(payload, index=0))
                self.assertEqual(len(service.history.records), expected)
            self.assertEqual(service.history.records[0]["final_password"], "found")
            self.assertEqual(service.history.records[0]["status"], "cracked")
        finally:
            service.shutdown()


if __name__ == "__main__":
    unittest.main()
