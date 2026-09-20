"""对比去重的三轮筛选、事务恢复、真实进程崩溃与统计验收。"""

from contextlib import closing
from dataclasses import replace
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from . import wordlist_compare as compare
from . import wordlist_compare_sources as sources
from . import wordlist_compare_store as storage
from . import wordlist_operations as engine
from .wordlist_resume import inspect_checkpoint, discard_checkpoint


def _crash_writer(request, sender):
    """仅在测试进程中，写出已提交批次和后续未提交尾部后立即退出。"""
    original_rows, original_flush = compare.raw_records, compare._flush_batch
    connect = sqlite3.connect

    class SmallCache(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql.startswith("PRAGMA cache_size="):
                sql = "PRAGMA cache_size=-64"
            return super().execute(sql, *args, **kwargs)

    def open_db(*args, **kwargs):
        return connect(*args, **dict(kwargs, factory=SmallCache))

    def due(store):
        return store.state["counts"]["input_lines"] == 128

    def flush(*args):
        original_flush(*args)
        output = args[5]
        if output is not None:
            output.flush()

    def rows(item, control, offset=0):
        with closing(original_rows(item, control, offset)) as records:
            for number, row in enumerate(records, 1):
                if str(item[0]) in request.targets and number == 2049:
                    sender.send("tail-written")
                    os._exit(77)
                yield row
    try:
        with patch.object(compare, "_BATCH_ROWS", 128), patch.object(compare, "raw_records", rows), \
                patch.object(compare, "_flush_batch", flush), patch.object(storage.CompareStore, "due", due), \
                patch.object(storage.sqlite3, "connect", open_db):
            engine.run_wordlist_operation(request, None, None)
    except Exception as exc:
        sender.send(("error", repr(exc)))
    finally:
        sender.close()


class CompareRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ref = self.file("reference.txt", b"removed\n")
        self.target = self.file("target.txt", b"".join(f"password{i:06d}\n".encode() for i in range(100)))
        out = self.root / "out"
        self.request = engine.WordlistRequest("compare", (str(self.ref),), str(out),
            targets=(str(self.target),), memory_mb=16, compare_inner_dedup=True,
            resume_dir=str(out / (".wordlist-resume-" + "a" * 32)))

    def file(self, name, raw):
        path = self.root / name
        path.write_bytes(raw)
        return path

    def state(self):
        with closing(sqlite3.connect(Path(self.request.resume_dir) / "compare.sqlite")) as db:
            return json.loads(db.execute("SELECT value FROM state WHERE id=1").fetchone()[0])

    def pause(self, reference=False):
        event, original = Event(), compare.raw_records
        selected = self.ref if reference else self.target
        def rows(item, control, offset=0):
            with closing(original(item, control, offset)) as records:
                for number, row in enumerate(records, 1):
                    if item[0] == selected and number == 10:
                        event.set()
                    yield row
        with patch.object(compare, "_BATCH_ROWS", 4), patch.object(compare, "raw_records", rows):
            with self.assertRaises(engine.WordlistCancelled):
                engine.run_wordlist_operation(self.request, event, None)

    def test_pause_reference_and_target_resume_from_exact_boundary(self):
        for reference in (True, False):
            with self.subTest(reference=reference):
                self.ref.write_bytes(b"".join(f"reference{i:06d}\n".encode() for i in range(20)))
                self.pause(reference)
                saved = self.state()
                self.assertEqual(saved["line"], 8)
                offsets, original = [], compare.raw_records
                def rows(item, control, offset=0):
                    offsets.append((item[0], offset))
                    yield from original(item, control, offset)
                with patch.object(compare, "raw_records", rows):
                    result = engine.run_wordlist_operation(replace(self.request, memory_mb=128, performance="high"), None, None)
                self.assertEqual(offsets[0], (self.ref if reference else self.target, saved["offset"]))
                self.assertEqual(Path(result["files"][0]).read_bytes(), self.target.read_bytes())
                self.assertEqual((result["input_lines"], result["output_lines"]), (100, 100))
                self.assertGreaterEqual(result["elapsed_seconds"], saved["elapsed"])
                discard_checkpoint(self.request)
                self.request = replace(self.request, resume_dir=str(self.root / "out" / (".wordlist-resume-" + "b" * 32)))

    def test_three_stages_size_gate_hash_once_and_duplicate_notice(self):
        ref_copy = self.file("reference-copy.txt", self.ref.read_bytes())
        target_copy = self.file("target-copy.txt", self.target.read_bytes())
        cross = self.file("cross.txt", self.ref.read_bytes())
        unequal = self.file("unequal.txt", b"differs\n")
        request = replace(self.request, inputs=(str(self.ref), str(ref_copy)),
                          targets=tuple(map(str, [self.target, target_copy, cross, unequal])))
        messages = []
        result = engine.run_wordlist_operation(request, None, messages.append)
        stages = [v["milestone"]["scope"] for v in messages if v.get("milestone", {}).get("event") == "duplicate_check_started"]
        self.assertEqual(stages, ["参考字典内部", "目标字典内部", "参考与目标交叉"])
        self.assertEqual(result["duplicate_files"], 3)
        self.assertEqual({row["path"] for row in result["duplicate_sources"]},
                         set(map(str, [ref_copy, target_copy, cross])))
        self.assertEqual(len(result["files"]), 2)
        hash_events = [v["milestone"]["source"] for v in messages if v.get("milestone", {}).get("event") == "hash_started"]
        self.assertEqual(len(hash_events), len(set(hash_events)))
        self.assertEqual(result["hashed_input_bytes"], sum(p.stat().st_size for p in [self.ref, ref_copy, self.target, target_copy, cross, unequal]))
        self.assertEqual(result["input_lines"], 101)

    def test_digest_collision_does_not_remove_different_bytes(self):
        self.target.write_bytes(b"differs\n")
        class Collision:
            def update(self, _): pass
            def hexdigest(self): return "0" * 64
        with patch.object(sources.hashlib, "sha256", Collision):
            result = engine.run_wordlist_operation(self.request, None, None)
        self.assertEqual(result["duplicate_files"], 0)
        self.assertEqual(Path(result["files"][0]).read_bytes(), self.target.read_bytes())

    def test_reference_filter_rows_never_make_negative_target_statistics(self):
        self.ref.write_bytes(b"x\ny\nz\n")
        self.target.write_bytes(b"password\nshort\npassword\n")
        result = engine.run_wordlist_operation(replace(self.request, filter_length=True), None, None)
        self.assertEqual((result["reference_lines"], result["input_lines"], result["output_lines"],
                          result["filtered_lines"], result["duplicate_lines"]), (3, 3, 1, 1, 1))

    def test_bad_line_skips_only_that_line_and_preserves_later_raw_bytes(self):
        self.target.write_bytes(b"abcdefgh\n\xff\nijklmnop\r\n")
        result = engine.run_wordlist_operation(replace(self.request, filter_length=True), None, None)
        self.assertEqual(result["skipped_lines"], 1)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"abcdefgh\nijklmnop\r\n")

    def test_corrupt_display_summary_keeps_transaction_database(self):
        self.pause()
        stage = Path(self.request.resume_dir)
        (stage / "compare.json").write_text("{", encoding="utf-8")
        with patch.object(storage.sqlite3, "connect", side_effect=AssertionError("no UI SQLite access")):
            view = inspect_checkpoint(self.request)
        self.assertTrue(view["pending_recovery"])
        result = engine.run_wordlist_operation(self.request, None, None)
        self.assertEqual(result["output_lines"], 100)

    def test_missing_committed_output_or_database_is_not_silently_recreated(self):
        self.pause()
        stage, saved = Path(self.request.resume_dir), self.state()
        output = stage / "result" / next(iter(saved["names"].values()))
        output.unlink()
        with self.assertRaisesRegex(ValueError, "丢失"):
            engine.run_wordlist_operation(self.request, None, None)
        (stage / "compare.sqlite").unlink()
        with self.assertRaisesRegex(ValueError, "丢失"):
            inspect_checkpoint(self.request)
        self.assertEqual(len(self.target.read_bytes().splitlines()), 100)

    def test_real_crash_rolls_back_tail_and_index_without_losing_later_lines(self):
        raw = b"".join((f"password{i:06d}-" + "a" * 100 + "\n").encode() for i in range(3000))
        self.target.write_bytes(raw)
        context = multiprocessing.get_context("spawn")
        receiver, sender = context.Pipe(duplex=False)
        process = context.Process(target=_crash_writer, args=(self.request, sender))
        try:
            process.start()
            sender.close()
            self.assertTrue(receiver.poll(20))
            self.assertEqual(receiver.recv(), "tail-written")
            process.join(5)
            self.assertEqual(process.exitcode, 77)
            stage = Path(self.request.resume_dir)
            view = inspect_checkpoint(self.request)
            self.assertEqual(view["line_statistics"]["input_lines"], 128)
            summary = json.loads((stage / "compare.json").read_text(encoding="utf-8"))
            name = next(iter(summary["names"].values()))
            self.assertGreater((stage / "result" / name).stat().st_size, summary["sizes"][name])
            result = engine.run_wordlist_operation(self.request, None, None)
            self.assertEqual(Path(result["files"][0]).read_bytes(), raw)
            self.assertEqual((result["input_lines"], result["output_lines"]), (3000, 3000))
        finally:
            if process.pid is not None:
                if process.is_alive():
                    process.terminate()
                    process.join(5)
                process.close()
            receiver.close()
            sender.close()

    def test_reference_first_then_internal_priority_and_single_target_read(self):
        small = self.file("small.txt", b"removed\nsame\n")
        self.target.write_bytes(b"removed\nsame\nsame\nlarge-only\n")
        original, reads = compare.raw_records, []
        def rows(item, control, offset=0):
            reads.append(item[0])
            yield from original(item, control, offset)
        with patch.object(compare, "raw_records", rows):
            result = engine.run_wordlist_operation(replace(self.request,
                targets=(str(self.target), str(small)), dedup_prefer_large=False), None, None)
        self.assertEqual(reads, [self.ref, small, self.target])
        self.assertEqual([Path(p).read_bytes() for p in result["files"]], [b"large-only\n", b"same\n"])

    def test_cancel_after_ready_resumes_without_rereading_inputs(self):
        event = Event()
        def report(payload):
            if payload.get("phase") == "完成":
                event.set()
        with self.assertRaises(engine.WordlistCancelled):
            engine.run_wordlist_operation(self.request, event, report)
        with patch.object(compare, "raw_records", side_effect=AssertionError("must not reread")):
            result = engine.run_wordlist_operation(self.request, None, None)
        self.assertEqual(result["output_lines"], 100)
        again = engine.run_wordlist_operation(self.request, None, None)
        self.assertEqual(again, result)

    def test_missing_zero_length_committed_output_cannot_be_published(self):
        self.target.write_bytes(b"removed\nremoved\n")
        event = Event()
        def report(payload):
            if payload.get("phase") == "完成":
                event.set()
        with self.assertRaises(engine.WordlistCancelled):
            engine.run_wordlist_operation(self.request, event, report)
        saved = self.state()
        name = next(iter(saved["names"].values()))
        self.assertEqual(saved["sizes"][name], 0)
        (Path(self.request.resume_dir) / "result" / name).unlink()
        with self.assertRaisesRegex(ValueError, "丢失"):
            engine.run_wordlist_operation(self.request, None, None)

    def test_hash_pause_keeps_completed_digests_for_resume(self):
        copy = self.file("reference-copy.txt", self.ref.read_bytes())
        self.request = replace(self.request, inputs=(str(self.ref), str(copy)))
        event = Event()
        def report(payload):
            row = payload.get("milestone", {})
            if row.get("event") == "hash_started" and row["source"] == str(copy):
                event.set()
        with self.assertRaises(engine.WordlistCancelled):
            engine.run_wordlist_operation(self.request, event, report)
        self.assertIn("0", self.state()["hashes"])
        messages = []
        engine.run_wordlist_operation(self.request, None, messages.append)
        hashed = [v["milestone"]["source"] for v in messages
                  if v.get("milestone", {}).get("event") == "hash_started"]
        self.assertNotIn(str(self.ref), hashed)

    def test_read_progress_monotonic_and_excludes_whole_file_duplicates(self):
        copy = self.file("copy.txt", self.target.read_bytes())
        messages, original = [], engine._Control.report
        def report(control, *args, **kwargs):
            control.last = float("-inf")
            return original(control, *args, **kwargs)
        with patch.object(compare, "_BATCH_ROWS", 4), patch.object(engine._Control, "report", report):
            result = engine.run_wordlist_operation(replace(self.request, targets=(str(self.target), str(copy))), None, messages.append)
        values = [v["current"] for v in messages if "phase" in v]
        self.assertEqual(values, sorted(values))
        self.assertEqual(values[-1], 10000)
        self.assertEqual(self.state()["read_total"], self.ref.stat().st_size + self.target.stat().st_size)
        self.assertEqual(result["input_lines"], 100)
        self.assertEqual(storage.CHECKPOINT_SECONDS, 900)


if __name__ == "__main__":
    unittest.main()
