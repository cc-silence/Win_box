"""Background completion transactions, UI responsiveness and durability barriers."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import Mock, patch
from PySide6.QtCore import QObject, QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from .crack_service import CrackService
from .models import CrackTarget
from .state_store import CrackStateStore
from modules.config_services.capture_settings_manager import CaptureSettingsManager


class SyntheticWorker(QObject):
    def __init__(self, targets):
        super().__init__()
        self._thread = object()
        self._cancel = Event()
        self._targets = targets
        self._password_result_taken = False
        self.rest_schedule = Mock()

    def runner_request_stop(self):
        self._cancel.set()


class StateCommitQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.service = CrackService()
        self.service.configure_state(self.manager)
        self.service.work_dir = lambda: self.root
        self.service.cache_maintenance.enqueue = Mock()
        self.service._run_after_action = Mock()
        self.rows = tuple(CrackTarget(target_id=str(i), hash_file=str(self.root / f"{i}.22000"),
            ssid=f"Synthetic-{i}", status="running") for i in range(2))
        self.service.snapshot = replace(self.service.snapshot, targets=self.rows, task_state="running")
        self.service._last_options = {"auto_open_dir": False, "notify_on_cracked": False,
                                      "output_dir": str(self.root / "output")}
        self.assertTrue(self.service._persist_targets())
        self.service._worker = SyntheticWorker(self.rows)
        self.notices = []
        self.service.taskFinishedNotice.connect(lambda *args: self.notices.append(args))

    def pump(self, predicate, seconds=5):
        end = time.monotonic() + seconds
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.002)
        self.assertTrue(predicate(), "background operation exceeded test deadline")

    def tearDown(self):
        self.service.shutdown()
        self.pump(lambda: self.service._state_committer is None or not self.service._state_committer.pending)
        self.service._worker = None
        self.service.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.temp.cleanup()

    def complete(self):
        for index, target in enumerate(self.rows):
            self.service._on_target_done({"target_id": target.target_id, "index": index, "exhausted": True})
        self.service._on_queue_done({"cracked": 0, "failed": 0})

    def test_slow_disk_does_not_block_ui_or_publish_early_notice(self):
        entered, release = Event(), Event()
        original = self.service._state_store.save
        threads = []
        def save(*args, **kwargs):
            threads.append(get_ident())
            if not entered.is_set():
                entered.set()
                if not release.wait(3):
                    raise OSError("synthetic disk test timed out")
            return original(*args, **kwargs)
        try:
            with patch.object(self.service._state_store, "save", side_effect=save):
                self.complete()
                self.assertTrue(entered.wait(1))
                self.assertEqual(self.notices, [])
                self.assertTrue(self.service.is_busy)
                self.app.processEvents()
                self.assertTrue(self.service._state_committer.pending)
                release.set()
                self.pump(lambda: not self.service.is_busy)
        finally:
            release.set()
        self.assertTrue(threads)
        self.assertNotIn(get_ident(), threads)
        self.assertEqual(len(self.notices), 1)
        saved = CrackStateStore(self.manager).load_state()
        self.assertEqual([row["status"] for row in saved["targets"]], ["exhausted"] * 2)
        self.assertEqual(saved["completion_outbox"], [])
        self.assertEqual(len(self.service.history.records), 2)

    def test_failed_disk_suppresses_success_actions_and_keeps_old_state(self):
        with patch.object(self.service._state_store, "save", side_effect=OSError("synthetic disk full")):
            self.complete()
            self.pump(lambda: not self.service.is_busy)
        self.assertIn("synthetic disk full", self.service._state_error)
        self.service._run_after_action.assert_not_called()
        self.assertEqual(self.service.history.records, ())
        self.assertEqual([row["status"] for row in CrackStateStore(self.manager).load()],
                         ["running"] * 2)

    def test_password_export_and_notice_wait_for_durable_password(self):
        entered, release = Event(), Event()
        original = self.service._state_store.save
        exported = []
        def save(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                if not release.wait(3):
                    raise OSError("synthetic disk test timed out")
            return original(*args, **kwargs)
        def export(target, password):
            saved = CrackStateStore(self.manager).load()
            self.assertEqual(saved[0]["final_password"], password)
            exported.append(target.target_id)
            return str(self.root / "result.txt")
        try:
            with patch.object(self.service._state_store, "save", side_effect=save), patch.object(
                    self.service, "_write_password_file", side_effect=export):
                self.service._on_target_done({"index": 0, "cracked": True, "password": "synthetic"})
                self.assertTrue(entered.wait(1))
                self.assertEqual(exported, [])
                self.service._on_target_done({"index": 1, "exhausted": True})
                self.service._on_queue_done({"cracked": 1, "failed": 0})
                release.set()
                self.pump(lambda: not self.service.is_busy)
        finally:
            release.set()
        self.assertEqual(exported, ["0"])
        self.assertEqual([target.status for target in self.service.snapshot.targets], ["cracked", "exhausted"])
        self.assertEqual(len(self.service.history.records), 2)

    def test_shutdown_waits_for_pending_commit_without_restarting_work(self):
        entered, release = Event(), Event()
        original = self.service._state_store.save
        def save(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                if not release.wait(3):
                    raise OSError("synthetic disk test timed out")
            return original(*args, **kwargs)
        try:
            with patch.object(self.service._state_store, "save", side_effect=save):
                self.complete()
                self.assertTrue(entered.wait(1))
                self.service.shutdown()
                self.assertTrue(self.service.has_activity)
                release.set()
                self.pump(lambda: not self.service.has_activity)
        finally:
            release.set()
        self.assertEqual(self.notices, [])
        self.assertEqual(len(self.service.history.records), 2)

    def test_stale_history_projection_cannot_undo_deletion(self):
        self.complete()
        self.pump(lambda: not self.service.is_busy)
        history = self.service.history
        old = history.store.load_state()
        revision = history.store._snapshots.revision
        history.delete(clear=True)
        history.accept_committed(old, revision)
        self.assertEqual(history.records, ())
        self.assertEqual(history.store.load_state()["targets"], [])


if __name__ == "__main__":
    unittest.main()
