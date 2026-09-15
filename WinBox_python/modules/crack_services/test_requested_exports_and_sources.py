"""密码补导出及坏字典隔离回归；全部使用临时合成数据。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from .crack_service import CrackService
from .models import CrackTarget, TargetGroup
from .password_export import write_password_file
from .wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation
from . import wordlist_resume as resume
from .wordlist_intake import IntakeRequest, collect_wordlist_paths
from modules.config_services.capture_settings_manager import CaptureSettingsManager


class RequestedExportSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def source(self, name, data=b"password1\npassword2\n"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path)

    def request(self, inputs, resumable=False, **kw):
        output = self.root / "out"
        return WordlistRequest("auto", tuple(inputs), str(output), memory_mb=16,
            resume_dir=str(output / (".wordlist-resume-" + "1" * 32)) if resumable else "", **kw)

    def test_missing_source_and_bad_line_are_separate_failure_boundaries(self):
        good = self.source("good.txt")
        bad = self.source("bad.txt", b"password1\nunique-before-error\n\xff\n")
        missing = str(self.root / "missing.txt")
        for resumable in (False, True):
            result = run_wordlist_operation(self.request((bad, missing, good), resumable, filter_length=True), None, None)
            self.assertEqual({r["path"] for r in result["skipped_sources"]}, {missing})
            self.assertEqual(len(result["files"]), 2)
            self.assertEqual({line for path in result["files"] for line in Path(path).read_bytes().splitlines()},
                             {b"password1", b"password2", b"unique-before-error"})
            self.assertEqual(result["input_lines"], 5)
            self.assertEqual(result["skipped_lines"], 1)

    def test_bom_unicode_converted_and_bad_bom_skipped(self):
        good = self.source("unicode.txt", "password1\npassword2\n".encode("utf-16"))
        bad = self.source("broken.txt", b"\xff\xfeA")
        result = run_wordlist_operation(self.request((bad, good), True, filter_chinese=True), None, None)
        self.assertEqual(result["skipped_lines"], 1)
        self.assertEqual({line for path in result["files"] for line in Path(path).read_bytes().splitlines()},
                         {b"password1", b"password2"})

    def test_all_missing_completes_without_fake_files(self):
        for resumable in (False, True):
            result = run_wordlist_operation(self.request((str(self.root / "absent.txt"),), resumable), None, None)
            self.assertEqual(result["files"], [])
            self.assertEqual(result["output_lines"], 0)
            self.assertEqual(len(result["skipped_sources"]), 1)

    def test_resume_missing_source_rebuilds_keys_for_remaining_dictionary(self):
        large = self.source("large.txt", b"password1\n" * 6000)
        small = self.source("small.txt", b"password1\npassword2\n")
        request = self.request((large, small), True)
        event = Event()
        original = resume.raw_records
        def interrupted(*args):
            for i, row in enumerate(original(*args)):
                if i == 4500:
                    event.set()
                yield row
        with patch.object(resume, "raw_records", interrupted), self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, event, None)
        Path(large).unlink()
        result = run_wordlist_operation(request, None, None)
        self.assertEqual(len(result["files"]), 1)
        self.assertEqual(set(Path(result["files"][0]).read_bytes().splitlines()), {b"password1", b"password2"})
        self.assertTrue(result["skipped_sources"])

    def test_write_keeps_other_groups_previous_files_and_format(self):
        groups = (TargetGroup("a", "First"), TargetGroup("b", "Second"))
        target = CrackTarget("fixture.22000", "source.cap", ssid="fixture", target_id="x", group_id="a")
        one = Path(write_password_file(target, " pass word ", str(self.root), groups))
        before = one.read_bytes()
        two = Path(write_password_file(replace(target, group_id="b"), "other-value", str(self.root), groups))
        again = Path(write_password_file(target, "new-value", str(self.root), groups))
        self.assertEqual(one.read_bytes(), before)
        self.assertEqual(one.parent.name, "First")
        self.assertEqual(two.parent.name, "Second")
        self.assertNotEqual(one, again)
        self.assertEqual(len(one.read_text(encoding="utf-8").splitlines()), 3)
        self.assertTrue(one.read_text(encoding="utf-8").endswith(" pass word \n"))

    def test_export_failure_keeps_password_after_restart_and_group_reexport(self):
        manager = CaptureSettingsManager(self.root / "settings.json")
        service = CrackService()
        service.configure_state(manager)
        group = service.add_group("First")
        target = CrackTarget(self.source("input.22000"), "source.cap", ssid="fixture", target_id="x", group_id=group)
        service._commit_structure(targets=(target,))
        service._last_options = {"output_dir": str(self.root), "auto_open_dir": False}
        with patch.object(service, "_write_password_file", side_effect=PermissionError("synthetic disk denied")):
            service._on_target_done({"target_id": "x", "cracked": True, "password": "fixture-pass"})
        self.assertEqual(service.snapshot.targets[0].status, "cracked")
        self.assertEqual(service.password_for_display(service.snapshot.targets[0]), "fixture-pass")
        self.assertEqual(service.snapshot.targets[0].result_file, "")
        rebuilt = CrackService()
        rebuilt.configure_state(manager)
        self.assertEqual(rebuilt.password_for_display(rebuilt.snapshot.targets[0]), "fixture-pass")
        self.assertTrue(rebuilt.export_group_passwords_async(group, {"output_dir": str(self.root)}))
        deadline = time.monotonic() + 10
        while rebuilt._background_job is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertIsNone(rebuilt._background_job)
        self.assertTrue(Path(rebuilt.snapshot.targets[0].result_file).is_file())
        service.deleteLater()
        rebuilt.deleteLater()
        self.app.processEvents()

    def test_encoded_and_literal_hex_export_are_distinct(self):
        target = CrackTarget("fixture.22000", "source.cap", ssid="fixture")
        raw = "$HEX[fffe]"
        encoded = Path(write_password_file(target, raw, str(self.root), (), encoded=True))
        literal = Path(write_password_file(target, raw, str(self.root), ()))
        self.assertNotEqual(encoded.read_bytes(), literal.read_bytes())
        self.assertIn(raw, encoded.read_text(encoding="utf-8"))

    def test_cancelled_target_success_still_exports_without_popup(self):
        service = CrackService()
        manager = CaptureSettingsManager(self.root / "settings.json")
        service.configure_state(manager)
        group = service.add_group("First")
        target = CrackTarget(self.source("input.22000"), "source.cap", ssid="fixture", target_id="x", group_id=group)
        service._commit_structure(targets=(target,))
        service._last_options = {"output_dir": str(self.root)}
        service.snapshot = replace(service.snapshot, task_state="stopping")
        notices = []
        service.passwordFound.connect(lambda *args: notices.append(args))
        service._on_target_done({"target_id": "x", "cracked": True, "password": "fixture-pass"})
        self.assertEqual(service.snapshot.targets[0].status, "cracked")
        self.assertTrue(Path(service.snapshot.targets[0].result_file).is_file())
        self.assertEqual(notices, [])
        service.deleteLater()
        self.app.processEvents()

    def test_folder_intake_recursive_filtered_deduplicated_cancelled(self):
        first = self.source("folder/first.txt")
        second = self.source("folder/sub/second.dic")
        self.source("folder/ignored.exe")
        request = IntakeRequest((str(self.root / "folder"), first), "inputs")
        result = collect_wordlist_paths(request, Event(), lambda _: None)
        self.assertEqual(set(result["files"]), {first, second})
        event = Event()
        event.set()
        with self.assertRaises(InterruptedError):
            collect_wordlist_paths(request, event, lambda _: None)
