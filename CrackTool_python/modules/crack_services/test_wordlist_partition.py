"""新分区引擎的精确性、来源归属、核对输出及恢复边界测试；仅临时合成数据。"""

from collections import Counter
from dataclasses import replace
from pathlib import Path
import json
import multiprocessing
import os
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import uuid

from . import wordlist_partition_input as intake
from . import wordlist_partition_output as output
from . import wordlist_partition_worker as leaf
from . import wordlist_partition_pool as pool
from .wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation
from .wordlist_resume import inspect_checkpoint, discard_checkpoint
from .wordlist_process import run_isolated, ProcessCancellation


def _crash_after_checkpoint(request, sender):
    """实际退出写入进程，留下已保存边界之后的分区尾部。"""
    original = intake.raw_records
    def rows(*args):
        for number, row in enumerate(original(*args), 1):
            if number == 8193:
                intake.CHECKPOINT_SECONDS = 900
            if number == 24577:
                sender.send("crash-ready")
                os._exit(77)
            yield row
    try:
        with patch.object(intake, "CHECKPOINT_SECONDS", 0), patch.object(intake, "raw_records", rows):
            run_wordlist_operation(request, None, None)
    except Exception as exc:
        sender.send(repr(exc))
    finally:
        sender.close()


class PartitionEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def source(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def request(self, paths, **kwargs):
        target = self.root / uuid.uuid4().hex
        return WordlistRequest("auto", tuple(map(str, paths)), str(target),
            memory_mb=16, timeout_seconds=45, resume_dir=str(target / (".wordlist-resume-" + uuid.uuid4().hex)), **kwargs)

    def values(self, result, field="files"):
        return [Counter(Path(path).read_bytes().splitlines()) for path in result[field]]

    def test_audit_preserves_each_duplicate_and_filtered_raw_line(self):
        a = self.source("a.txt", b"abcdefgh\nabcdefgh\nshort\nijklmnop\n")
        b = self.source("b.txt", b"abcdefgh\nzzzzzzzz\n\xff\n")
        result = run_wordlist_operation(self.request([a, b], save_removed=True, filter_length=True), None, None)
        self.assertEqual(self.values(result), [Counter([b"abcdefgh", b"ijklmnop"]), Counter([b"zzzzzzzz"])])
        self.assertEqual(self.values(result, "duplicate_files_output"), [Counter([b"abcdefgh"]), Counter([b"abcdefgh"])])
        self.assertEqual([Path(p).read_bytes() for p in result["filtered_files_output"]], [b"short\n", b"\xff\n"])
        self.assertEqual((result["input_lines"], result["output_lines"], result["duplicate_lines"],
            result["filtered_lines"], result["skipped_lines"]), (7, 3, 2, 1, 1))
        for original, kept, removed, filtered in zip([a, b], self.values(result),
                self.values(result, "duplicate_files_output"), self.values(result, "filtered_files_output")):
            self.assertEqual(Counter(original.read_bytes().splitlines()), kept + removed + filtered)

    def test_real_crash_discards_future_bytes_and_restores_saved_offset(self):
        data = b"".join(f"pass{i:08d}\n".encode() for i in range(30000))
        source = self.source("a.txt", data + data)
        request = self.request([source], save_removed=True)
        context = multiprocessing.get_context("spawn")
        receiver, sender = context.Pipe(duplex=False)
        child = context.Process(target=_crash_after_checkpoint, args=(request, sender))
        try:
            child.start()
            sender.close()
            self.assertTrue(receiver.poll(20))
            self.assertEqual(receiver.recv(), "crash-ready")
            child.join(5)
            self.assertEqual(child.exitcode, 77)
            checkpoint = inspect_checkpoint(request)
            self.assertGreater(checkpoint["current"], 0)
            offsets = []
            original = intake.raw_records
            def rows(item, control, offset=0):
                offsets.append(offset)
                yield from original(item, control, offset)
            with patch.object(intake, "raw_records", rows):
                result = run_wordlist_operation(request, None, None)
            self.assertEqual(offsets, [8192 * len(b"pass00000000\n")])
            self.assertEqual(result["input_lines"], 60000)
            self.assertEqual(self.values(result)[0], Counter(data.splitlines()))
            self.assertEqual(self.values(result, "duplicate_files_output")[0], Counter(data.splitlines()))
        finally:
            if child.pid is not None:
                if child.is_alive():
                    child.terminate()
                    child.join(5)
                child.close()
            receiver.close()
            sender.close()

    def test_locked_primary_uses_newest_backup_checkpoint(self):
        from .wordlist_partition_files import atomic_json, read_json
        path = self.root / "partition.json"
        atomic_json(path, dict(offset=1))
        original = Path.replace
        def replace_file(source, target):
            if Path(target) == path:
                raise PermissionError("synthetic primary lock")
            return original(source, target)
        with patch.object(Path, "replace", replace_file):
            atomic_json(path, dict(offset=2))
        self.assertEqual(read_json(path), dict(offset=2))
        atomic_json(path, dict(offset=3))
        self.assertEqual(read_json(path), dict(offset=3))
        self.assertFalse(path.with_suffix(".recovery.json").exists())

    def test_recursive_split_pause_resumes_at_exact_record_boundary(self):
        from .wordlist_operations import _Control
        stage = self.root / "split-stage"
        stage.mkdir()
        path = stage / "input.bin"
        with path.open("wb") as stream:
            for index in range(100):
                leaf.write_record(stream, 0, f"password{index}".encode())
        job = dict(id="0000", path="input.bin", size=path.stat().st_size, depth=0)
        request = self.request([path])
        event = Event()
        original = leaf.records
        def rows(*args):
            for number, row in enumerate(original(*args), 1):
                if number == 20:
                    event.set()
                yield row
        with patch.object(leaf, "records", rows), self.assertRaises(WordlistCancelled):
            leaf.split_partition(stage, job, _Control(request, event, None))
        result = leaf.split_partition(stage, job, _Control(request, None, None))
        keys = Counter(key for child in result["children"] for _, key, _ in original(stage / child["path"]))
        self.assertEqual(keys, Counter(f"password{i}".encode() for i in range(100)))

    def test_malformed_display_checkpoint_becomes_recoverable_error(self):
        from .wordlist_partition_files import atomic_json
        from .wordlist_partition_engine import inspect_partition
        stage = self.root / "stage"
        stage.mkdir()
        atomic_json(stage / "partition.json", dict(owner=stage.name, phase="partition"))
        with self.assertRaises(ValueError):
            inspect_partition(stage, dict(request={}))

    def test_merge_audit_without_resume_argument(self):
        a = self.source("a.txt", b"abcdefgh\nabcdefgh\nshort\n")
        b = self.source("b.txt", b"abcdefgh\nijklmnop\n")
        request = replace(self.request([a, b], save_removed=True, filter_length=True), operation="merge", resume_dir="")
        result = run_wordlist_operation(request, None, None)
        self.assertEqual(len(result["files"]), 1)
        self.assertEqual(self.values(result)[0], Counter([b"abcdefgh", b"ijklmnop"]))
        self.assertEqual(self.values(result, "duplicate_files_output"), [Counter([b"abcdefgh"])] * 2)
        self.assertFalse(list(Path(request.output_dir).glob(".wordlist-resume-*")))

    def test_file_duplicates_and_same_names_are_not_lost(self):
        data = b"abcdefgh\nabcdefgh\nshort\n"
        paths = [self.source("one/a.txt", data), self.source("two/a.txt", data)]
        result = run_wordlist_operation(self.request(paths, save_removed=True, filter_length=True), None, None)
        self.assertEqual(result["duplicate_files"], 1)
        self.assertEqual(self.values(result, "duplicate_files_output"),
                         [Counter({b"abcdefgh": 1})])
        self.assertEqual(self.values(result, "filtered_files_output"), [Counter([b"short"])])
        self.assertEqual(len(result["files"]), 1)
        self.assertEqual(result["input_lines"], 3)
        self.assertEqual(result["duplicate_sources"], [dict(path=str(paths[1]), duplicate_of=str(paths[0]))])
        self.assertEqual([path.read_bytes() for path in paths], [data, data])

    def test_small_large_priority_and_parallel_match(self):
        a = self.source("a.txt", b"samepass\nlargeonly\n" * 500)
        b = self.source("b.txt", b"samepass\nsmallonly\n")
        for prefer in (True, False):
            request = self.request([a, b], save_removed=True, dedup_prefer_large=prefer)
            expected = run_wordlist_operation(request, None, None)
            with patch.object(pool, "partition_resources", return_value=(2, 1024 * 1024)):
                actual = run_wordlist_operation(self.request([a, b], save_removed=True,
                    dedup_prefer_large=prefer), None, None)
            for key in ("files", "duplicate_files_output", "filtered_files_output"):
                self.assertEqual(self.values(actual, key), self.values(expected, key))
            self.assertEqual(actual["dedup_workers"], 2)
            winner = 0 if prefer else 1
            self.assertIn(b"samepass", self.values(actual)[winner])
            self.assertNotIn(b"samepass", self.values(actual)[1 - winner])

    def test_pause_input_restores_lists_and_truncates_uncommitted_tails(self):
        path = self.source("a.txt", b"abcdefgh\nshort\n" * 30)
        request = self.request([path], save_removed=True, filter_length=True)
        cancel = Event()
        original = intake.raw_records
        def rows(*args):
            for number, row in enumerate(original(*args), 1):
                if number == 12:
                    cancel.set()
                yield row
        with patch.object(intake, "raw_records", rows), self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, cancel, None)
        checkpoint = inspect_checkpoint(request)
        self.assertEqual(checkpoint["request"]["inputs"], [str(path)])
        self.assertTrue(checkpoint["request"]["save_removed"])
        for file in (Path(request.resume_dir) / "input").iterdir():
            with file.open("ab") as stream:
                stream.write(b"UNCOMMITTED")
        result = run_isolated(request, ProcessCancellation(), lambda _: None)
        self.assertEqual(result["input_lines"], 60)
        self.assertEqual(self.values(result, "duplicate_files_output"), [Counter({b"abcdefgh": 29})])
        self.assertEqual(self.values(result, "filtered_files_output"), [Counter({b"short": 30})])
        discard_checkpoint(request)
        self.assertFalse(Path(request.resume_dir).exists())
        self.assertTrue(Path(result["files"][0]).exists())

    def test_pause_leaf_restores_seen_keys_and_duplicate_multiplicity(self):
        path = self.source("a.txt", b"abcdefgh\n" * 1000 + b"ijklmnop\n")
        request = self.request([path], save_removed=True)
        cancel = Event()
        original = leaf.records
        def rows(*args):
            for number, row in enumerate(original(*args), 1):
                if number == 100:
                    cancel.set()
                yield row
        with patch.object(leaf, "records", rows), self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, cancel, None)
        result = run_wordlist_operation(request, None, None)
        self.assertEqual(self.values(result, "duplicate_files_output"), [Counter({b"abcdefgh": 999})])
        self.assertEqual(result["output_lines"], 2)

    def test_pause_output_has_no_duplicate_append_on_resume(self):
        path = self.source("a.txt", b"".join(f"pass{i:08d}\n".encode() for i in range(1000)) * 2)
        request = self.request([path], save_removed=True)
        event = Event()
        original = output.records
        def rows(*args):
            for number, row in enumerate(original(*args), 1):
                if number == 4:
                    event.set()
                yield row
        with patch.object(output, "records", rows), self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, event, None)
        result = run_wordlist_operation(request, None, None)
        self.assertEqual(sum(self.values(result)[0].values()), 1000)
        self.assertEqual(sum(self.values(result, "duplicate_files_output")[0].values()), 1000)

    def test_recursive_split_is_exact_and_no_resume_database_created(self):
        path = self.source("a.txt", b"".join(f"pass{i:08d}\n".encode() for i in range(1000)) * 2)
        request = self.request([path], save_removed=True)
        with patch.object(intake, "bucket", return_value=0), patch.object(pool, "partition_resources", return_value=(1, 32768)):
            result = run_wordlist_operation(request, None, None)
        self.assertEqual(result["output_lines"], 1000)
        self.assertEqual(sum(self.values(result, "duplicate_files_output")[0].values()), 1000)
        self.assertFalse((Path(request.resume_dir) / "progress.sqlite").exists())
        self.assertTrue((Path(request.resume_dir) / "splits").is_dir())

    def test_disabled_does_not_create_audit_outputs_and_matches_legacy_algorithm(self):
        a = self.source("a.txt", b"abcdefgh\nabcdefgh\nonlyaaaa\n")
        b = self.source("b.txt", b"abcdefgh\nonlybbbb\n")
        request = self.request([a, b])
        actual = run_wordlist_operation(request, None, None)
        expected = run_wordlist_operation(replace(request, resume_dir=""), None, None)
        self.assertEqual(self.values(actual), self.values(expected))
        self.assertEqual(actual["duplicate_files_output"], [])
        self.assertEqual(actual["filtered_files_output"], [])
        self.assertFalse(any(path.is_dir() for path in Path(actual["output_dir"]).iterdir()))

    def test_unicode_filter_audit_preserves_original_encoding_and_invalid_line(self):
        data = b"\xff\xfe" + "abcdefgh\n短\nabcdefgh\n".encode("utf-16-le") + b"\x00\xd8\x0a\x00"
        path = self.source("utf16.txt", data)
        result = run_wordlist_operation(self.request([path], save_removed=True, filter_length=True), None, None)
        self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(),
                         b"\xff\xfe" + "短\n".encode("utf-16-le") + b"\x00\xd8\x0a\x00")
        self.assertEqual(self.values(result, "duplicate_files_output"), [Counter([b"abcdefgh"])])
        self.assertEqual(result["skipped_lines"], 1)

    def test_missing_input_skips_and_changed_existing_input_rejects(self):
        path = self.source("a.txt", b"abcdefgh\n")
        request = self.request([path, self.root / "missing.txt"], save_removed=True)
        result = run_wordlist_operation(request, None, None)
        self.assertEqual(len(result["skipped_sources"]), 1)
        self.assertEqual(result["output_lines"], 1)

    def test_completion_cancel_restores_without_rereading_input(self):
        path = self.source("a.txt", b"abcdefgh\nabcdefgh\n")
        request = self.request([path], save_removed=True)
        event = Event()
        def progress(value):
            if value.get("phase") == "完成":
                event.set()
        with self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, event, progress)
        with patch.object(intake, "raw_records", side_effect=AssertionError("unexpected reread")):
            result = run_wordlist_operation(request, None, None)
        self.assertEqual(result["output_lines"], 1)
        self.assertTrue(all(Path(p).exists() for p in result["duplicate_files_output"]))


if __name__ == "__main__":
    unittest.main()
