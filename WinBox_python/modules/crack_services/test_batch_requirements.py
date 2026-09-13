"""本批状态、完成事实、导入和近似时间的定向回归。"""

import os
import tempfile
import unittest
import time
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent
from .crack_service import CrackService
from .models import CrackTarget, CrackProgress
from .hashcat_runner import HashcatPlan
from .dictionary_completion import DictionaryCompletion
from .dictionary_availability import path_key
from .preset_completion import PresetCompletion
from .remaining_time import RemainingTime
from .target_groups import FolderIntakeJob
from .state_store import CrackStateStore
from modules.config_services.capture_settings_manager import CaptureSettingsManager


class BatchRequirementsTests(unittest.TestCase):
    """使用临时文件及假时钟，不执行外部引擎。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / "target.22000"
        self.target.write_bytes(b"synthetic")
        self.files = [self.root / f"{i}.txt" for i in range(3)]
        for file, size in zip(self.files, (300, 600, 900)):
            file.write_bytes(b"x" * size)
        self.plan = HashcatPlan(hash_file=str(self.target), dictionaries=tuple(map(str, self.files)),
                                session_dir=self.root / "session")

    def tearDown(self):
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_three_files_estimate_at_one_third_without_content_reads(self):
        now, events = [0], []
        ledger = RemainingTime(self.plan, events.append, Event(), lambda: now[0])
        with patch.object(Path, "open", side_effect=AssertionError("no content scan")):
            ledger.prepare()
        ledger.begin(1, (path_key(self.files[0]), ""))
        ledger.progress(dict(phase_id="a:compute", current=0, total=3000))
        now[0] = 2
        ledger.progress(dict(phase_id="a:compute", current=1000, total=3000))
        self.assertEqual(events[-1]["target_eta"], "约 00:00:34")
        ledger.progress({"paused": True})
        now[0] = 1002
        ledger.progress({"paused": False})
        ledger.progress(dict(phase_id="a:compute", current=1000, total=3000))
        self.assertEqual(events[-1]["target_eta"], "约 00:00:34")
        self.assertEqual(ledger.byte_rate, 50)

    def test_parsed_eta_rescales_bytes_and_labels_unknown_mask(self):
        events = []
        ledger = RemainingTime(replace(self.plan, mask="?1?1"), events.append, Event())
        ledger.prepare()
        ledger.begin(1, (path_key(self.files[0]), ""))
        ledger.progress(dict(phase_id="a:compute", current=1000, total=3000, eta="00:00:04"))
        self.assertEqual(events[-1]["target_eta"], "约 00:00:34（掩码待估）")
        ledger.cancel.set()
        with self.assertRaises(InterruptedError):
            ledger.finished()

    def test_preset_proof_shared_paths_mutation_and_early_found(self):
        settings = {"selected_dictionary_presets": ["one", "two"], "dictionary_presets": [
            dict(id="one", dictionaries=[dict(path=str(self.files[0]), enabled=True)]),
            dict(id="two", dictionaries=[dict(path=str(p), enabled=True) for p in self.files[:2]])]}
        roots = {path_key(p): (path_key(p),) for p in self.files}
        events = []
        proof = PresetCompletion(self.plan, settings, roots, events.append)
        proof.update()
        self.assertFalse(events)
        DictionaryCompletion(self.plan, (path_key(self.files[0]), "")).commit()
        proof.update()
        self.assertEqual(events, [("one",)])
        self.files[0].write_bytes(b"new content different size")
        proof.update()
        self.assertEqual(events, [("one",)])
        DictionaryCompletion(self.plan, (path_key(self.files[1]), "")).commit()
        proof.update()
        self.assertEqual(events[-1], ("two",))
        settings["dictionary_presets"][0]["dictionaries"].append(dict(path=str(self.files[2]), enabled=True))
        events.clear()
        PresetCompletion(self.plan, settings, roots, events.append).update()
        self.assertEqual(events, [("two",)])
        self.plan.skipped_sources[path_key(self.files[1])] = "unreadable"
        events.clear()
        PresetCompletion(self.plan, settings, roots, events.append).update()
        self.assertFalse(events)

    def test_state_reset_history_clear_and_persist_keep_password(self):
        manager = CaptureSettingsManager(self.root / "settings.json")
        service = CrackService()
        service.configure_state(manager)
        target = CrackTarget(hash_file=str(self.target), target_id="one", status="cracked", attempt=7,
                             selected=False, completed_preset_ids=("stable",), found_dictionary="found",
                             progress=CrackProgress(current=100, total=100), elapsed_seconds=9)
        service.snapshot = replace(service.snapshot, targets=(target,))
        service._final_passwords["one"] = " preserved password "
        self.assertTrue(service.reset_targets(("one",)))
        current = service.snapshot.targets[0]
        self.assertEqual(current, replace(target, status="pending", note="待跑。"))
        saved = CrackStateStore(manager).load()[0]
        self.assertEqual(saved["completed_preset_ids"], ["stable"])
        self.assertEqual(saved["final_password"], " preserved password ")
        self.assertTrue(service.clear_preset_history(("one",)))
        self.assertEqual(service.snapshot.targets[0].attempt, 8)
        self.assertFalse(service.snapshot.targets[0].completed_preset_ids)
        self.assertEqual(service.password_for_display(service.snapshot.targets[0]), " preserved password ")
        service.snapshot = replace(service.snapshot, task_state="running")
        self.assertFalse(service.clear_preset_history(("one",)))
        self.assertEqual(service.snapshot.targets[0].attempt, 8)

    def test_folder_permission_failure_does_not_drop_supported_siblings(self):
        folder = self.root / "intake"
        folder.mkdir()
        nested = folder / "nested"
        nested.mkdir()
        for name in ("one.22000", "bad.hccapx", "skip.unknown"):
            (folder / name).write_bytes(b"fixture")
        (nested / "two.hc22000").write_bytes(b"fixture")
        original = Path.lstat
        def metadata(path, *args, **kwargs):
            if path.name == "bad.hccapx":
                raise PermissionError("injected permission error")
            return original(path, *args, **kwargs)
        job = FolderIntakeJob("intake", ((str(folder),), ""))
        with patch.object(Path, "lstat", metadata):
            job._run()
        self.assertFalse(job.error)
        entries, groups, _names, notes, _diagnostics = job.result
        self.assertEqual({Path(path).name for path, _group in entries}, {"one.22000", "two.hc22000"})
        self.assertEqual(len(groups), 1)
        self.assertTrue(any(str(folder / "bad.hccapx") in note and "permission" in note for note in notes))
        self.assertTrue(any(str(folder / "skip.unknown") in note for note in notes))

    def test_import_paths_saved_separately_after_success_and_not_after_cancel(self):
        folder = self.root / "folder"
        nested = folder / "nested"
        nested.mkdir(parents=True)
        line = "WPA*01*" + "12" * 16 + "*021122334455*0266778899aa*74657374***\n"
        file = nested / "sample.hc22000"
        file.write_text(line, encoding="ascii")
        (nested / "skip.bin").write_bytes(b"not a capture")
        service = CrackService()
        service.configure_state(CaptureSettingsManager(self.root / "import-settings.json"))
        events = []
        service.importDirectoriesChanged.connect(events.append)
        accept = [True]
        service.importPrepared.connect(lambda prepared: service.finish_import_preparation(prepared, {}, accept[0]))

        def wait():
            deadline = time.monotonic() + 5
            while service.has_activity and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.001)
            self.assertFalse(service.has_activity)

        try:
            with patch.object(Path, "home", return_value=self.root):
                self.assertTrue(service.prepare_import_async((str(folder),), {}))
                wait()
                self.assertEqual(len(service.snapshot.targets), 1)
                self.assertEqual(CaptureSettingsManager.resolve_path(events[-1]["import_folder_dir"]), folder)
                self.assertTrue(service.prepare_import_async((str(file),), {}))
                wait()
                self.assertEqual(CaptureSettingsManager.resolve_path(events[-1]["import_dir"]), nested)
                before = list(events)
                accept[0] = False
                self.assertTrue(service.prepare_import_async((str(folder),), {}))
                wait()
                self.assertEqual(events, before)
        finally:
            service.shutdown()
            wait()
            service.deleteLater()


if __name__ == "__main__":
    unittest.main()
