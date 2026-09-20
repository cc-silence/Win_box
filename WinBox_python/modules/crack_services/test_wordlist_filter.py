"""过滤模式定向回归：不判重、字符边界、原字节、暂停与崩溃尾部回退。"""

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from . import wordlist_filter as filtering
from . import wordlist_operations as engine
from .wordlist_partition_files import read_json
from .wordlist_resume import discard_checkpoint, inspect_checkpoint


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.a = self.root / "a.txt"
        self.a.write_bytes(b"short\nabcdefgh\nabcdefgh\nlastgood\n")
        self.request = engine.WordlistRequest("filter", (str(self.a),), str(self.root / "out"),
            memory_mb=16, filter_length=True,
            resume_dir=str(self.root / "out" / (".wordlist-resume-" + "a" * 32)))

    def run_filter(self, request=None, callback=None, event=None):
        return engine.run_wordlist_operation(request or self.request, event, callback)

    def test_keeps_duplicates_including_identical_files_and_does_not_build_index(self):
        b = self.root / "b.txt"
        b.write_bytes(self.a.read_bytes())
        with patch("modules.crack_services.wordlist_sources.unique_sources", side_effect=AssertionError("no hashing")), \
             patch("modules.crack_services.wordlist_entry_store.open_entries", side_effect=AssertionError("no index")):
            result = self.run_filter(replace(self.request, inputs=(str(self.a), str(b))))
        expected = b"abcdefgh\nabcdefgh\nlastgood\n"
        self.assertEqual([Path(p).read_bytes() for p in result["files"]], [expected, expected])
        self.assertEqual((result["input_lines"], result["output_lines"], result["filtered_lines"]), (8, 6, 2))
        self.assertEqual(result["duplicate_lines"], 0)
        self.assertTrue(all(Path(p).name.startswith("过滤_") for p in result["files"]))
        self.assertEqual(self.a.read_bytes(), b.read_bytes())
        self.assertFalse(list(Path(self.request.resume_dir).glob("entries*")))

    def test_length_boundaries_han_and_non_han_unicode(self):
        values = ["a" * 7, "a" * 8, "a" * 64, "a" * 65, "abcdefgh汉", "abcdefgh🍏", "abcdefgh，", " abcdef "]
        self.a.write_bytes(("\n".join(values) + "\n").encode())
        result = self.run_filter(replace(self.request, filter_chinese=True))
        self.assertEqual(Path(result["files"][0]).read_bytes(),
                         ("\n".join([values[i] for i in (1, 2, 5, 6, 7)]) + "\n").encode())
        self.assertEqual(result["filtered_lines"], 3)

    def test_han_only_does_not_apply_length_limit(self):
        self.a.write_bytes("a\n密码\n🍏\n".encode())
        result = self.run_filter(replace(self.request, filter_length=False, filter_chinese=True))
        self.assertEqual(Path(result["files"][0]).read_bytes(), "a\n🍏\n".encode())

    def test_utf16_original_encoding_line_endings_and_audit(self):
        text = "abcdefgh\r\n短\nabcdefgh\nlastgood"
        self.a.write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
        result = self.run_filter(replace(self.request, save_removed=True, filter_chinese=True))
        self.assertEqual(Path(result["files"][0]).read_bytes(),
                         b"\xff\xfe" + "abcdefgh\r\nabcdefgh\nlastgood".encode("utf-16-le"))
        self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(),
                         b"\xff\xfe" + "短\n".encode("utf-16-le"))
        self.assertFalse((Path(result["output_dir"]) / "去掉的重复密码").exists())

    def test_encoding_error_only_skips_bad_row_and_preserves_gb18030(self):
        legacy = "密码123456".encode("gb18030") + b"\n"
        self.a.write_bytes(b"abcdefgh\n\xff\n" + legacy + b"lastgood\n")
        result = self.run_filter(replace(self.request, save_removed=True))
        self.assertEqual(result["skipped_lines"], 1)
        self.assertEqual(result["legacy_lines"], 1)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"abcdefgh\n" + legacy + b"lastgood\n")
        self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(), b"\xff\n")

    def _pause(self):
        self.a.write_bytes(b"short\nabcdefgh\n" * 10)
        event = Event()
        original = filtering.raw_records
        clock = [100.0]
        def rows(*args):
            with closing(original(*args)) as source:
                for number, row in enumerate(source, 1):
                    clock[0] += 1
                    if number == 10:
                        event.set()
                    yield row
        with patch.object(filtering, "_BATCH_ROWS", 4), patch.object(filtering, "raw_records", rows), \
                patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]):
            with self.assertRaises(engine.WordlistCancelled):
                self.run_filter(event=event)
        return inspect_checkpoint(self.request)

    def test_pause_restart_recovers_position_counts_resources_and_elapsed(self):
        saved = self._pause()
        self.assertEqual(saved["line_statistics"]["input_lines"], 8)
        self.assertEqual(saved["line_statistics"]["filtered_lines"], 4)
        self.assertGreater(saved["elapsed_seconds"], 0)
        offsets = []
        original = filtering.raw_records
        def rows(item, control, offset=0):
            offsets.append(offset)
            yield from original(item, control, offset)
        with patch.object(filtering, "raw_records", rows):
            result = self.run_filter(replace(self.request, memory_mb=32, performance="high"))
        self.assertEqual(offsets, [len(b"short\nabcdefgh\n" * 4)])
        self.assertGreaterEqual(result["elapsed_seconds"], saved["elapsed_seconds"])
        self.assertEqual(result["output_lines"], 10)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"abcdefgh\n" * 10)

    def test_crash_after_periodic_checkpoint_discards_only_uncommitted_tail(self):
        self.a.write_bytes(b"short\nabcdefgh\n" * 10)
        report = engine._Control.report
        def unthrottled(control, *args, **kwargs):
            control.last = float("-inf")
            return report(control, *args, **kwargs)
        def crash(value):
            if "已读取 12 行" in value.get("detail", ""):
                raise RuntimeError("simulated process crash")
        with patch.object(filtering, "_BATCH_ROWS", 4), patch.object(filtering, "CHECKPOINT_SECONDS", 0), \
                patch.object(engine._Control, "report", unthrottled):
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                self.run_filter(replace(self.request, save_removed=True), crash)
        request = replace(self.request, save_removed=True)
        saved = inspect_checkpoint(request)
        self.assertEqual(saved["line_statistics"]["input_lines"], 8)
        owner = read_json(Path(request.resume_dir) / "owner.json")
        name = owner["state"]["names"][0]
        self.assertGreater((Path(request.resume_dir) / "result" / name).stat().st_size,
                           owner["state"]["sizes"][name])
        result = self.run_filter(request)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"abcdefgh\n" * 10)
        self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(), b"short\n" * 10)

    def test_missing_committed_output_is_rejected_without_deleting_input(self):
        self._pause()
        owner = read_json(Path(self.request.resume_dir) / "owner.json")
        (Path(self.request.resume_dir) / "result" / owner["state"]["names"][0]).unlink()
        with self.assertRaisesRegex(ValueError, "缺失"):
            self.run_filter()
        self.assertTrue(self.a.is_file())

    def test_cancel_discards_only_checkpoint_and_keeps_published_result(self):
        self._pause()
        discard_checkpoint(self.request)
        self.assertFalse(Path(self.request.resume_dir).exists())
        self.assertTrue(self.a.is_file())
        result = self.run_filter()
        discard_checkpoint(self.request)
        self.assertTrue(Path(result["files"][0]).is_file())

    def test_recovery_after_publish_does_not_reprocess(self):
        result = self.run_filter()
        with patch.object(filtering, "raw_records", side_effect=AssertionError("already published")):
            self.assertEqual(self.run_filter(), result)

    def test_no_resume_api_still_uses_filter_and_cleans_temporary_files(self):
        request = replace(self.request, resume_dir="")
        result = self.run_filter(request)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"abcdefgh\nabcdefgh\nlastgood\n")
        self.assertFalse(list((self.root / "out").glob(".wordlist-resume-*")))

    def test_no_rules_rejected_without_creating_checkpoint(self):
        with self.assertRaisesRegex(ValueError, "至少勾选"):
            self.run_filter(replace(self.request, filter_length=False))
        self.assertFalse(Path(self.request.resume_dir).exists())

    def test_changed_source_and_rules_cannot_reuse_old_output(self):
        self._pause()
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.run_filter(replace(self.request, max_length=63))
        self.a.write_bytes(b"changedpassword\n")
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.run_filter()

    def test_locked_primary_checkpoint_recovers_from_backup(self):
        from .atomic_json import AtomicJsonSnapshots
        original = AtomicJsonSnapshots._atomic_write
        def locked(path, value):
            if path.name == "owner.json":
                raise PermissionError("simulated lock")
            return original(path, value)
        with patch.object(AtomicJsonSnapshots, "_atomic_write", side_effect=locked):
            saved = self._pause()
        self.assertEqual(saved["line_statistics"]["filtered_lines"], 4)
        result = self.run_filter()
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"abcdefgh\n" * 10)

    def test_empty_and_all_filtered_dictionaries_are_valid_outputs(self):
        self.a.write_bytes(b"")
        b = self.root / "b.txt"
        b.write_bytes(b"short\n")
        result = self.run_filter(replace(self.request, inputs=(str(self.a), str(b)), save_removed=True))
        self.assertEqual([Path(p).read_bytes() for p in result["files"]], [b"", b""])
        self.assertEqual([Path(p).read_bytes() for p in result["filtered_files_output"]], [b"", b"short\n"])

    def test_missing_source_initially_skipped_and_same_names_do_not_overwrite(self):
        other = self.root / "folder"
        other.mkdir()
        b = other / "a.txt"
        b.write_bytes(b"abcdefgh\n")
        request = replace(self.request, inputs=(str(self.a), str(b), str(self.root / "missing.txt")))
        result = self.run_filter(request)
        self.assertEqual(len(result["skipped_sources"]), 1)
        self.assertEqual([Path(p).name for p in result["files"]], ["过滤_a.txt", "过滤_a (2).txt"])

    def test_live_progress_is_whole_batch_and_logs_only_boundaries(self):
        b = self.root / "b.txt"
        b.write_bytes(self.a.read_bytes())
        values = []
        report = engine._Control.report
        def unthrottled(control, *args, **kwargs):
            control.last = float("-inf")
            return report(control, *args, **kwargs)
        with patch.object(filtering, "_BATCH_ROWS", 2), patch.object(engine._Control, "report", unthrottled):
            self.run_filter(replace(self.request, inputs=(str(self.a), str(b))), values.append)
        progress = [v for v in values if v.get("phase") == "过滤并保存结果"]
        currents = [v["current"] for v in progress]
        self.assertEqual(currents, sorted(currents))
        self.assertTrue(all(v["total"] == self.a.stat().st_size + b.stat().st_size for v in progress))
        self.assertTrue(any("规则过滤 2 行" in v["detail"] for v in progress))
        events = [v["source_result"] for v in values if "source_result" in v]
        self.assertEqual(len(events), 2)
        self.assertTrue(all(v["event"] == "filter_written" for v in events))


if __name__ == "__main__":
    unittest.main()
