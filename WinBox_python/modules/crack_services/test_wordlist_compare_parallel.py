"""对比多进程验收：完整字节、优先级、暂停换进程数及跨库提交失败。"""

from contextlib import closing
from dataclasses import replace
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from . import test_wordlist_compare_recovery as fixture
from . import wordlist_entry_store as entries
from . import wordlist_compare as compare
from . import wordlist_compare_store as storage
from .wordlist_parallel_store import ParallelEntries
from .wordlist_operations import run_wordlist_operation
from .wordlist_resume import discard_checkpoint


class CompareParallelTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.CompareRecoveryTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.request = replace(self.case.request, memory_mb=512)

    def test_parallel_matches_serial_and_preserves_priority_and_raw_bytes(self):
        case = self.case
        small = case.file("small.txt", b"removed\nsame\n")
        case.target.write_bytes(b"same\r\nremoved\nother\nother\nlast\r")
        for inner in (False, True):
            for large in (False, True):
                request = replace(case.request, resume_dir="", targets=(str(small), str(case.target)),
                                  compare_inner_dedup=inner, dedup_prefer_large=large)
                with patch.object(entries, "resource_plan", return_value=(1, 32768)):
                    serial = run_wordlist_operation(request, None, None)
                with patch.object(entries, "resource_plan", return_value=(2, 32768)):
                    parallel = run_wordlist_operation(request, None, None)
                self.assertEqual(parallel["compare_workers"], 2)
                self.assertEqual(len(set(parallel["compare_worker_pids"])), 2)
                self.assertNotIn(os.getpid(), parallel["compare_worker_pids"])
                self.assertEqual([Path(p).read_bytes() for p in serial["files"]],
                                 [Path(p).read_bytes() for p in parallel["files"]])
                for key in ("input_lines", "output_lines", "duplicate_lines", "filtered_lines"):
                    self.assertEqual(serial[key], parallel[key])
                self.assertFalse(set(parallel["compare_worker_pids"]) &
                                 {p.pid for p in multiprocessing.active_children()})

    def test_pause_resume_changes_worker_count_without_changing_partition_mapping(self):
        case = self.case
        with patch.object(entries, "resource_plan", return_value=(2, 32768)):
            case.pause()
        saved = case.state()
        self.assertEqual(saved["entry_storage"]["layout"], "membership-v1")
        with closing(sqlite3.connect(Path(case.request.resume_dir) / "entries-00.sqlite")) as db:
            self.assertEqual([row[1] for row in db.execute("PRAGMA table_info(entries)")], ["value", "born"])
        self.assertEqual(saved["line"], 8)
        self.assertEqual(saved["entry_storage"]["shards"], 4)
        with patch.object(entries, "resource_plan", return_value=(3, 32768)):
            result = run_wordlist_operation(replace(case.request, performance="high"), None, None)
        self.assertEqual(result["compare_workers"], 3)
        self.assertEqual(Path(result["files"][0]).read_bytes(), case.target.read_bytes())
        self.assertEqual(case.state()["entry_storage"], saved["entry_storage"])
        discard_checkpoint(case.request)

    def test_prepared_target_keys_roll_back_when_master_checkpoint_fails(self):
        case = self.case
        original = ParallelEntries.prepare
        def fail(store, state):
            original(store, state)
            if state["counts"]["input_lines"] > 0:
                raise OSError("simulated root commit failure")
        with patch.object(entries, "resource_plan", return_value=(2, 32768)), \
                patch.object(compare, "_BATCH_ROWS", 4), patch.object(storage, "CHECKPOINT_SECONDS", 0), \
                patch.object(ParallelEntries, "prepare", fail):
            with self.assertRaisesRegex(OSError, "simulated"):
                run_wordlist_operation(case.request, None, None)
        self.assertEqual(case.state()["counts"]["input_lines"], 0)
        with patch.object(entries, "resource_plan", return_value=(2, 32768)):
            result = run_wordlist_operation(case.request, None, None)
        self.assertEqual(result["output_lines"], 100)
        self.assertEqual(Path(result["files"][0]).read_bytes(), case.target.read_bytes())

    def test_hash_partition_collision_keeps_different_values(self):
        case = self.case
        with patch.object(entries, "resource_plan", return_value=(2, 32768)), \
                patch("modules.crack_services.wordlist_parallel_store.zlib.crc32", return_value=0):
            result = run_wordlist_operation(case.request, None, None)
        self.assertEqual(Path(result["files"][0]).read_bytes(), case.target.read_bytes())

    def test_missing_shard_never_silently_recreates_an_empty_reference(self):
        case = self.case
        with patch.object(entries, "resource_plan", return_value=(2, 32768)):
            case.pause()
        shard = Path(case.request.resume_dir) / "entries-00.sqlite"
        shard.unlink()
        with self.assertRaisesRegex(ValueError, "丢失"):
            run_wordlist_operation(case.request, None, None)

    def test_legacy_single_index_checkpoint_remains_resumable(self):
        case = self.case
        with patch.object(entries, "resource_plan", return_value=(1, 32768)):
            case.pause()
        self.assertNotIn("entry_storage", case.state())
        with patch.object(entries, "resource_plan", return_value=(3, 32768)):
            result = run_wordlist_operation(case.request, None, None)
        self.assertEqual(result["compare_workers"], 1)
        self.assertEqual(Path(result["files"][0]).read_bytes(), case.target.read_bytes())

    def test_legacy_tagged_parallel_checkpoint_remains_resumable(self):
        case = self.case
        original = entries.open_entries
        def tagged(*args, **kwargs):
            return original(*args, **dict(kwargs, membership=False))
        with patch.object(entries, "resource_plan", return_value=(2, 32768)), \
                patch.object(entries, "open_entries", tagged):
            case.pause()
        self.assertNotIn("layout", case.state()["entry_storage"])
        with patch.object(entries, "resource_plan", return_value=(3, 32768)):
            result = run_wordlist_operation(case.request, None, None)
        self.assertEqual(Path(result["files"][0]).read_bytes(), case.target.read_bytes())


if __name__ == "__main__":
    unittest.main()
