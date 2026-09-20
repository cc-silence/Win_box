"""对比核对输出验收：分类、字节守恒、资源档位、恢复及写入失败边界。"""

from collections import Counter
import codecs
import multiprocessing
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

from . import test_wordlist_compare_recovery as fixture
from . import wordlist_compare as compare
from . import wordlist_entry_store as entries
from .wordlist_operations import run_wordlist_operation
from .wordlist_resume import discard_checkpoint
from .wordlist_partition_files import AppendFiles


def _crash_audit_writer(request, sender):
    """复用真实崩溃夹具，强制把未提交核对尾部写到文件后再退出。"""
    original = compare._flush_batch
    def flush(*args):
        original(*args)
        if args[4].audit is not None:
            args[4].audit.close()
    with patch.object(compare, "_flush_batch", flush):
        fixture._crash_writer(request, sender)


class CompareAuditTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.CompareRecoveryTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.request = replace(self.case.request, save_removed=True, memory_mb=512)

    def test_internal_toggle_and_filters_preserve_every_removed_row(self):
        case = self.case
        case.ref.write_bytes(b"reference1\nshort\n")
        case.target.write_bytes(b"reference1\r\nabcdefgh\r\nabcdefgh\nshared00\nlongonly0\nshort\n" +
                                "汉字abcd12\n".encode() + b"\xff\n")
        small = case.file("small.txt", b"shared00\nsmallonly\n")
        for inner in (False, True):
            request = replace(case.request, resume_dir="", targets=(str(case.target), str(small)),
                              compare_inner_dedup=inner, filter_length=True, filter_chinese=True)
            result = run_wordlist_operation(request, None, None)
            kept = [Path(p).read_bytes() for p in result["files"]]
            dup = [Path(p).read_bytes() for p in result["duplicate_files_output"]]
            filtered = [Path(p).read_bytes() for p in result["filtered_files_output"]]
            self.assertEqual(dup, [b"reference1\r\n" + (b"abcdefgh\n" if inner else b""),
                                   b"shared00\n" if inner else b""])
            self.assertEqual(filtered, [b"short\n" + "汉字abcd12\n".encode() + b"\xff\n", b""])
            self.assertEqual((result["filtered_lines"], result["skipped_lines"]), (2, 1))
            for index, source in enumerate((case.target, small)):
                self.assertEqual(Counter(source.read_bytes().splitlines(keepends=True)),
                                 Counter((kept[index] + dup[index] + filtered[index]).splitlines(keepends=True)))

    def test_serial_and_parallel_audit_match_for_both_priorities(self):
        case = self.case
        case.target.write_bytes(b"removed\npassword0\npassword0\npassword1\nshort\n")
        small = case.file("small.txt", b"password0\n")
        for prefer in (False, True):
            request = replace(case.request, resume_dir="", targets=(str(case.target), str(small)),
                              filter_length=True, dedup_prefer_large=prefer)
            outputs = []
            for workers in (1, 2):
                with patch.object(entries, "resource_plan", return_value=(workers, 32768)):
                    result = run_wordlist_operation(request, None, None)
                outputs.append([[Path(p).read_bytes() for p in result[key]]
                                for key in ("files", "duplicate_files_output", "filtered_files_output")])
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual(outputs[0][0][1], b"" if prefer else b"password0\n")

    def test_pause_resume_restores_all_three_file_lengths(self):
        case = self.case
        case.target.write_bytes(b"removed\npassword0\npassword0\nshort\n" * 12)
        case.request = replace(case.request, filter_length=True)
        with patch.object(entries, "resource_plan", return_value=(2, 32768)):
            case.pause()
        saved = case.state()
        self.assertEqual(len(saved["sizes"]), 3)
        root = Path(case.request.resume_dir) / "result"
        for name in saved["sizes"]:
            with (root / name).open("ab") as stream:
                stream.write(b"uncommitted-tail\n")
        with patch.object(entries, "resource_plan", return_value=(3, 32768)):
            result = run_wordlist_operation(case.request, None, None)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"password0\n")
        self.assertEqual(Path(result["duplicate_files_output"][0]).read_bytes(), b"password0\n" * 23)
        self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(), b"removed\nshort\n" * 12)
        discard_checkpoint(case.request)

    def test_unicode_and_bad_line_preserve_original_bytes_and_later_lines(self):
        case = self.case
        encode = lambda value: value.encode("utf-16-le")
        case.ref.write_bytes(b"reference0\n")
        bad = b"\x00\xd8\n\x00"
        case.target.write_bytes(codecs.BOM_UTF16_LE + encode("reference0\npassword0\r\npassword0\nshort\n汉字abcd12\n") + bad + encode("lastgood\n"))
        result = run_wordlist_operation(replace(case.request, filter_length=True, filter_chinese=True), None, None)
        self.assertEqual(Path(result["files"][0]).read_bytes(), codecs.BOM_UTF16_LE + encode("password0\r\nlastgood\n"))
        self.assertEqual(Path(result["duplicate_files_output"][0]).read_bytes(), codecs.BOM_UTF16_LE + encode("reference0\npassword0\n"))
        self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(), codecs.BOM_UTF16_LE + encode("short\n汉字abcd12\n") + bad)
        self.assertEqual(result["skipped_lines"], 1)

    def test_disabled_and_whole_file_duplicates_create_no_extra_audit(self):
        case = self.case
        copy = case.file("copy.txt", case.target.read_bytes())
        cross = case.file("cross.txt", case.ref.read_bytes())
        request = replace(case.request, resume_dir="", targets=(str(case.target), str(copy), str(cross)))
        for save in (False, True):
            result = run_wordlist_operation(replace(request, save_removed=save), None, None)
            self.assertEqual(result["duplicate_files"], 2)
            self.assertEqual(len(result["files"]), 1)
            self.assertEqual(len(result["duplicate_files_output"]), int(save))
            self.assertEqual(len(result["filtered_files_output"]), int(save))
            self.assertEqual(len(list(Path(result["output_dir"]).rglob("*.txt"))), 3 if save else 1)

    def test_missing_even_empty_committed_audit_rejects_resume(self):
        case = self.case
        case.pause()
        state = case.state()
        name = next(iter(state["audit_names"].values()))["duplicates"]
        self.assertEqual(state["sizes"][name], 0)
        (Path(case.request.resume_dir) / "result" / name).unlink()
        with self.assertRaisesRegex(ValueError, "丢失"):
            run_wordlist_operation(case.request, None, None)

    def test_failed_audit_sync_does_not_publish_and_resume_replays_batch(self):
        case = self.case
        case.target.write_bytes(b"removed\npassword0\npassword0\nshort\n")
        case.request = replace(case.request, filter_length=True)
        original = AppendFiles.sync
        def fail(files):
            if files.sizes:
                raise OSError("synthetic audit disk full")
            return original(files)
        with patch.object(AppendFiles, "sync", fail), self.assertRaisesRegex(OSError, "disk full"):
            run_wordlist_operation(case.request, None, None)
        self.assertEqual(case.state()["counts"]["input_lines"], 0)
        self.assertFalse(list(Path(case.request.output_dir).glob("wordlist-*")))
        result = run_wordlist_operation(case.request, None, None)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"password0\n")
        self.assertEqual(Path(result["duplicate_files_output"][0]).read_bytes(), b"password0\n")
        self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(), b"removed\nshort\n")

    def test_same_filename_targets_get_matching_disambiguated_audit_names(self):
        case = self.case
        folder = case.root / "other"
        folder.mkdir()
        other = folder / case.target.name
        other.write_bytes(b"password000000\npassword000000\n")
        result = run_wordlist_operation(replace(case.request, targets=(str(case.target), str(other))), None, None)
        for kept, dup, filtered in zip(result["files"], result["duplicate_files_output"], result["filtered_files_output"]):
            suffix = Path(kept).name[3:]
            self.assertEqual(Path(dup).name, "重复_" + suffix)
            self.assertEqual(Path(filtered).name, "过滤_" + suffix)
        self.assertEqual(len({Path(p).name for p in result["duplicate_files_output"]}), 2)

    def test_real_crash_rolls_back_all_outputs_and_preserves_every_later_row(self):
        case = self.case
        case.ref.write_bytes(b"reference0\n")
        keys = [f"password{i:06d}\n".encode() for i in range(1000)]
        case.target.write_bytes(b"".join(b"reference0\n" + key + key + b"short\n" for key in keys))
        case.request = replace(case.request, filter_length=True)
        context = multiprocessing.get_context("spawn")
        receiver, sender = context.Pipe(duplex=False)
        process = context.Process(target=_crash_audit_writer, args=(case.request, sender))
        try:
            process.start()
            sender.close()
            self.assertTrue(receiver.poll(20))
            self.assertEqual(receiver.recv(), "tail-written")
            process.join(5)
            self.assertEqual(process.exitcode, 77)
            saved = case.state()
            self.assertEqual(saved["counts"]["input_lines"], 128)
            root = Path(case.request.resume_dir) / "result"
            for name, size in saved["sizes"].items():
                self.assertGreater((root / name).stat().st_size, size)
            result = run_wordlist_operation(case.request, None, None)
            self.assertEqual(Path(result["files"][0]).read_bytes(), b"".join(keys))
            self.assertEqual(Path(result["duplicate_files_output"][0]).read_bytes(), b"".join(b"reference0\n" + key for key in keys))
            self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(), b"short\n" * 1000)
        finally:
            if process.pid is not None:
                if process.is_alive():
                    process.terminate()
                    process.join(5)
                process.close()
            receiver.close()
            sender.close()


if __name__ == "__main__":
    unittest.main()
