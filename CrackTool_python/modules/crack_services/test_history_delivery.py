"""Fault-injected completion delivery using isolated state and synthetic results."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from .crack_service import CrackService
from .models import CrackTarget, TargetGroup
from .state_store import CrackStateStore
from modules.config_services.capture_settings_manager import CaptureSettingsManager


class SimulatedCrash(BaseException):
    pass


class HistoryDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="history-delivery-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.services = []
        self.service = self.restart()
        self.target = CrackTarget(target_id="test", hash_file=str(self.root / "input.22000"),
                                  ssid="Fixture", ssid_hex=b"Fixture".hex(), bssid="a41122334455",
                                  status="running", group_id="folder")
        self.service.snapshot = replace(self.service.snapshot, targets=(self.target,),
                                        groups=(TargetGroup("folder", "Original folder"),),
                                        root_order=("folder",), task_state="running")
        self.service._last_options = {"auto_open_dir": False}
        self.assertTrue(self.service._persist_targets())

    def tearDown(self):
        for service in self.services:
            service.shutdown()
            service.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.services.clear()

    def restart(self):
        service = CrackService(self.app)
        self.services.append(service)
        service.configure_state(self.manager)
        self.assertFalse(service._state_error, service._state_error)
        return service

    def saved(self):
        return CrackStateStore(self.manager).load_state()

    def complete(self, **payload):
        self.service._on_target_done(dict(index=0, worked=True, **payload))

    def test_crash_between_task_commit_and_history_commit(self):
        with patch.object(self.service.history, "record_completed", side_effect=SimulatedCrash):
            with self.assertRaises(SimulatedCrash):
                self.complete()
        saved = self.saved()
        self.assertEqual(saved["targets"][0]["status"], "exhausted")
        self.assertEqual(len(saved["completion_outbox"]), 1)
        restored = self.restart()
        self.assertEqual(len(restored.history.records), 1)
        self.assertEqual(restored.history.groups[0].name, "Original folder")
        self.assertEqual(self.saved()["completion_outbox"], [])
        self.assertEqual(len(self.restart().history.records), 1)

    def test_cracked_password_committed_before_export_or_history(self):
        with patch.object(self.service.history, "record_completed", side_effect=SimulatedCrash):
            with self.assertRaises(SimulatedCrash):
                self.complete(cracked=True, password="fixture-only", found_dictionary="tiny.txt")
        restored = self.restart()
        record = restored.history.records[0]
        self.assertEqual(record["status"], "cracked")
        self.assertEqual(record["final_password"], "fixture-only")
        self.assertEqual(record["found_dictionary"], "tiny.txt")

    def test_history_commit_then_crash_before_ack_is_idempotent(self):
        original = self.service._state_store.save
        calls = 0
        def save(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise SimulatedCrash
            return original(*args, **kwargs)
        with patch.object(self.service._state_store, "save", side_effect=save):
            with self.assertRaises(SimulatedCrash):
                self.complete()
        self.assertEqual(len(self.service.history.records), 1)
        self.assertEqual(len(self.saved()["completion_outbox"]), 1)
        restored = self.restart()
        self.assertEqual(len(restored.history.records), 1)
        self.assertEqual(self.saved()["completion_outbox"], [])

    def test_deleted_history_not_resurrected_after_ack_failure(self):
        original = self.service._state_store.save
        def save(*args, **kwargs):
            if not kwargs.get("completion_outbox"):
                raise OSError("ack denied")
            return original(*args, **kwargs)
        with patch.object(self.service._state_store, "save", side_effect=save):
            self.complete()
        self.assertEqual(len(self.saved()["completion_outbox"]), 1)
        self.service.history.delete(clear=True)
        watermark = self.service.history.sequence
        restored = self.restart()
        self.assertEqual(restored.history.records, ())
        self.assertEqual(restored.history.sequence, watermark)
        self.assertEqual(self.saved()["completion_outbox"], [])

    def test_failed_history_and_deleted_queue_still_recover_folder(self):
        with patch.object(self.service.history, "record_completed", side_effect=OSError("history disk full")):
            self.complete()
            self.service.snapshot = replace(self.service.snapshot, targets=(), groups=(), root_order=(), task_state="idle")
            self.assertTrue(self.service._persist_targets())
        self.assertEqual(self.saved()["targets"], [])
        restored = self.restart()
        self.assertEqual(len(restored.history.records), 1)
        self.assertEqual(restored.history.groups[0].name, "Original folder")

    def test_no_history_publish_when_task_commit_fails(self):
        with patch.object(self.service._state_store, "save", side_effect=OSError("task disk full")):
            self.complete()
        self.assertEqual(self.service.history.records, ())
        self.assertEqual(self.saved()["completion_outbox"], [])
        self.assertEqual(self.saved()["targets"][0]["status"], "running")

    def test_new_event_after_history_clear_uses_new_sequence(self):
        self.complete()
        first = self.service.history.sequence
        self.service.history.delete(clear=True)
        self.service.snapshot = replace(self.service.snapshot, targets=(self.target,), task_state="running")
        self.complete()
        self.assertGreater(self.service.history.sequence, first)
        self.assertEqual(len(self.restart().history.records), 1)

    def test_journal_validation_rejects_partial_or_nonterminal_entry(self):
        with patch.object(self.service.history, "record_completed", side_effect=SimulatedCrash):
            with self.assertRaises(SimulatedCrash):
                self.complete()
        saved = self.saved()
        for status in ("running", "interrupted", "failed"):
            entry = saved["completion_outbox"][0]
            bad = dict(saved, completion_outbox=[dict(entry, target=dict(entry["target"], status=status))])
            with self.assertRaises(ValueError):
                CrackStateStore.validate(bad)
        bad = dict(saved, completion_sequence=0)
        with self.assertRaises(ValueError):
            CrackStateStore.validate(bad)


if __name__ == "__main__":
    unittest.main()
