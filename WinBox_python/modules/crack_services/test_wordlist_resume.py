"""去重事务恢复回归：临时合成来源，不操作用户字典。"""

from dataclasses import replace
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from . import wordlist_resume as resume
from .wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation
from .wordlist_process import ProcessCancellation, run_isolated


class WordlistResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.txt"
        self.original = b"".join(f"password{i:08d}\n".encode() for i in range(12000))
        self.source.write_bytes(self.original)
        self.request = WordlistRequest("merge", (str(self.source),), str(self.root / "out"), memory_mb=16,
            resume_dir=str(self.root / "out" / (".wordlist-resume-" + "1" * 32)))

    def pause(self, request=None):
        request = request or self.request
        event = Event()
        original = resume.raw_records
        def records(*args):
            for number, row in enumerate(original(*args), 1):
                if number == 4500:
                    event.set()
                yield row
        with patch.object(resume, "raw_records", records), self.assertRaises(WordlistCancelled):
            resume._run_resumable(request, event, None)

    def test_committed_offset_resumes_in_new_process_without_lost_or_duplicate_lines(self):
        self.pause()
        database = Path(self.request.resume_dir) / "progress.sqlite"
        with closing(sqlite3.connect(database)) as db:
            count = db.execute("SELECT count(*) FROM entries").fetchone()[0]
        self.assertEqual(count, 4499)
        result = run_isolated(self.request, ProcessCancellation(), lambda _: None)
        self.assertEqual((result["input_lines"], result["output_lines"]), (12000, 12000))
        self.assertEqual(set(Path(result["files"][0]).read_bytes().splitlines()), set(self.original.splitlines()))
        self.assertEqual(self.source.read_bytes(), self.original)
        resume.discard_checkpoint(self.request)
        self.assertFalse(Path(self.request.resume_dir).exists())
        self.assertTrue(Path(result["files"][0]).exists())

    def test_resume_seeks_to_saved_line_boundary(self):
        self.pause()
        original = resume.raw_records
        offsets = []
        def records(item, control, offset=0):
            offsets.append(offset)
            yield from original(item, control, offset)
        with patch.object(resume, "raw_records", records):
            run_wordlist_operation(self.request, None, None)
        self.assertEqual(offsets, [len(b"password00000000\n") * 4499])

    def test_resume_accepts_new_resources_without_restarting(self):
        self.pause()
        changed = replace(self.request, memory_mb=128, performance="high")
        original = resume.raw_records
        offsets = []
        def records(item, control, offset=0):
            offsets.append(offset)
            yield from original(item, control, offset)
        with patch.object(resume, "raw_records", records):
            result = run_wordlist_operation(changed, None, None)
        self.assertEqual(offsets, [len(b"password00000000\n") * 4499])
        self.assertEqual(result["output_lines"], 12000)

    def test_changed_source_and_settings_rejected_without_deleting_original(self):
        self.pause()
        with self.assertRaisesRegex(ValueError, "变化"):
            run_wordlist_operation(replace(self.request, filter_length=True), None, None)
        self.source.write_bytes(self.original + b"changed\n")
        with self.assertRaisesRegex(ValueError, "变化"):
            run_wordlist_operation(self.request, None, None)
        resume.discard_checkpoint(self.request)
        self.assertEqual(self.source.read_bytes(), self.original + b"changed\n")

    def test_unicode_duplicate_sources_and_filters_match_original_engine(self):
        for encoding in ("utf-8", "utf-16", "utf-32"):
            with self.subTest(encoding=encoding):
                self.source.write_bytes(("short\nabcdefgh\nabcdefgh\n中文密码1234\néééééééé\n" * 1000).encode(encoding))
                duplicate = self.root / "duplicate.txt"
                duplicate.write_bytes(self.source.read_bytes())
                request = replace(self.request, operation="auto", inputs=(str(self.source), str(duplicate)),
                                  filter_length=True, filter_chinese=True)
                self.pause(request)
                result = run_wordlist_operation(request, None, None)
                expected = run_wordlist_operation(replace(request, resume_dir=""), None, None)
                for key in ("input_lines", "output_lines", "filtered_lines", "duplicate_lines", "duplicate_files"):
                    self.assertEqual(result[key], expected[key], key)
                for left, right in zip(result["files"], expected["files"]):
                    self.assertEqual(set(Path(left).read_bytes().splitlines()), set(Path(right).read_bytes().splitlines()))
                resume.discard_checkpoint(request)
                # 每个子用例使用独立发布目录，避免复用已发布的任务标识。
                self.request = replace(self.request, resume_dir=str(self.root / "out" / (".wordlist-resume-" + {"utf-8": "2", "utf-16": "3", "utf-32": "4"}[encoding] * 32)))

    def test_all_filtered_and_binary_disabled(self):
        self.source.write_bytes(b"short\n\n")
        result = run_wordlist_operation(replace(self.request, filter_length=True), None, None)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"")
        self.assertEqual(result["filtered_lines"], 2)

    def test_cancel_before_publish_recovers_completed_dedup(self):
        event = Event()
        def callback(value):
            if value.get("phase") == "完成":
                event.set()
        with self.assertRaises(WordlistCancelled):
            run_wordlist_operation(self.request, event, callback)
        with patch.object(resume, "raw_records", side_effect=AssertionError("must not reread")):
            result = run_wordlist_operation(self.request, None, None)
        self.assertEqual(result["output_lines"], 12000)

    def test_cleanup_rejects_unowned_path(self):
        with self.assertRaises(ValueError):
            resume.discard_checkpoint(replace(self.request, resume_dir=str(self.root)))
        self.assertTrue(self.source.exists())

    def test_concurrent_resume_and_cleanup_are_rejected(self):
        self.pause()
        with resume._checkpoint_lock(Path(self.request.resume_dir)):
            with self.assertRaisesRegex(ValueError, "另一个任务"):
                run_wordlist_operation(self.request, None, None)
            with self.assertRaisesRegex(ValueError, "另一个任务"):
                resume.discard_checkpoint(self.request)
        result = run_wordlist_operation(self.request, None, None)
        self.assertEqual(result["output_lines"], 12000)

    def test_missing_checkpoint_data_is_not_silently_restarted(self):
        self.pause()
        (Path(self.request.resume_dir) / "progress.sqlite").unlink()
        with self.assertRaisesRegex(ValueError, "丢失"):
            run_wordlist_operation(self.request, None, None)
        resume.discard_checkpoint(self.request)
        self.assertEqual(self.source.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
