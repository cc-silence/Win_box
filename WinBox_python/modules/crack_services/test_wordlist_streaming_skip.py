"""单遍去重及来源级回滚回归，全部使用临时合成字典。"""

from contextlib import closing, contextmanager
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import uuid

from . import wordlist_operations as engine
from . import wordlist_resume as resume
from . import wordlist_encoding as encoding


class StreamingSkipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def source(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return str(path)

    def request(self, mode, inputs, resumable, **options):
        output = self.root / "out"
        return engine.WordlistRequest(mode, tuple(inputs), str(output), memory_mb=16,
            resume_dir=str(output / (".wordlist-resume-" + uuid.uuid4().hex)) if resumable else "",
            **options)

    def run_request(self, request, event=None, callback=None):
        if request.resume_dir and not Path(request.resume_dir).exists():
            return resume._run_resumable(request, event, callback)
        return engine.run_wordlist_operation(request, event, callback)

    def keys(self, result):
        return {key for path in result["files"] for key in Path(path).read_bytes().splitlines()}

    def test_length_limits_keep_equal_endpoints(self):
        source = self.source("lengths.txt", b"\n".join(b"a" * n for n in (7, 8, 63, 64)) + b"\n")
        for resumable in (False, True):
            result = self.run_request(self.request("auto", [source], resumable,
                filter_length=True, min_length=8, max_length=63))
            self.assertEqual(self.keys(result), {b"a" * 8, b"a" * 63})
            self.assertEqual(result["filtered_lines"], 2)

    def test_no_encoding_prescan_and_filter_runs_once_per_line(self):
        raw = "abcdefgh\nabcdefgh\nijklmnop\n".encode("utf-16")
        source = self.source("unicode.txt", raw)
        for resumable in (False, True):
            phases = []
            with patch.object(engine, "_filtered", wraps=engine._filtered) as filtered, \
                    patch.object(encoding, "raw_records", wraps=encoding.raw_records) as nonresume_reader, \
                    patch.object(resume, "raw_records", wraps=resume.raw_records) as resume_reader:
                result = self.run_request(self.request("merge", [source], resumable, filter_length=True),
                                          callback=lambda value: phases.append(value["phase"]))
            self.assertEqual(filtered.call_count, 3)
            self.assertEqual(nonresume_reader.call_count + resume_reader.call_count, 1)
            self.assertNotIn("校验字典编码", phases)
            self.assertEqual(self.keys(result), {b"abcdefgh", b"ijklmnop"})

    def test_bad_line_and_identical_copies_keep_valid_prefix_and_suffix(self):
        good = self.source("good.txt", b"common-key\nvalid-only\n")
        raw = b"common-key\ninvalid-only\n" * 20 + b"\xff\nafter-error\n"
        bad = self.source("bad.txt", raw)
        copy = self.source("copy.txt", raw)
        for resumable in (False, True):
            for mode in ("auto", "merge"):
                with self.subTest(resumable=resumable, mode=mode):
                    result = self.run_request(self.request(mode, [bad, copy, good], resumable, filter_length=True))
                    self.assertEqual(self.keys(result), {b"common-key", b"valid-only", b"invalid-only", b"after-error"})
                    self.assertEqual(len(result["files"]), 3 if mode == "auto" else 1)
                    self.assertFalse(result.get("skipped_sources"))
                    self.assertEqual(result["skipped_lines"], 2)
                    self.assertEqual((result["input_lines"], result["output_lines"], result["filtered_lines"]), (86, 4, 0))
                    self.assertEqual(result["duplicate_lines"], 80)

    def test_bad_file_after_good_file_preserves_previous_owner_and_counts(self):
        good = self.source("good.txt", b"common-key\nvalid-only\n")
        bad = self.source("bad.txt", b"common-key\ninvalid-only\n\xff\n")
        for resumable in (False, True):
            for mode in ("auto", "merge"):
                result = self.run_request(self.request(mode, [good, bad], resumable,
                    filter_length=True, dedup_prefer_large=False))
                self.assertEqual(self.keys(result), {b"common-key", b"valid-only", b"invalid-only"})
                self.assertEqual((result["input_lines"], result["output_lines"]), (5, 3))

    def test_bad_line_after_committed_pause_keeps_prefix_and_reads_suffix(self):
        raw = b"".join(f"candidate{i:08d}\n".encode() for i in range(5000))
        bad = self.source("bad.txt", raw + b"\xff\nafter-error\n")
        good = self.source("good.txt", b"candidate00000000\nvalid-only\n")
        for mode in ("auto", "merge"):
            request = self.request(mode, [bad, good], True, filter_length=True)
            event = Event()
            original = resume.raw_records
            def interrupt(*args):
                with closing(original(*args)) as records:
                    for number, row in enumerate(records):
                        if number == 4500:
                            event.set()
                        yield row
            with patch.object(resume, "raw_records", interrupt), self.assertRaises(engine.WordlistCancelled):
                self.run_request(request, event)
            with closing(sqlite3.connect(Path(request.resume_dir) / "progress.sqlite")) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0], 4500)
                state = json.loads(db.execute("SELECT value FROM state").fetchone()[0])
                self.assertEqual(state["source_baseline"]["input_lines"], 0)
            result = self.run_request(request)
            self.assertEqual(self.keys(result), set(raw.splitlines()) | {b"valid-only", b"after-error"})
            self.assertEqual((result["input_lines"], result["output_lines"]), (5004, 5002))
            self.assertEqual(result["skipped_lines"], 1)
            self.assertEqual(result["line_issues"][bad]["sample_lines"], [5001])

    def test_skip_notice_survives_pause_without_reopening_bad_file(self):
        bad = self.source("bad.txt", b"\xff\n")
        good = self.source("good.txt", b"valid-only\n" * 6000)
        request = self.request("merge", [bad, good], True, filter_length=True, dedup_prefer_large=False)
        original = resume.raw_records
        event = Event()
        def interrupt(*args):
            with closing(original(*args)) as records:
                for number, row in enumerate(records):
                    if str(args[0][0]) == good and number == 4500:
                        event.set()
                    yield row
        with patch.object(resume, "raw_records", interrupt), self.assertRaises(engine.WordlistCancelled):
            self.run_request(request, event)
        with patch.object(resume, "raw_records", wraps=original) as reader:
            result = self.run_request(request)
        self.assertEqual([str(call.args[0][0]) for call in reader.call_args_list], [good])
        self.assertEqual(result["line_issues"][bad]["sample_lines"], [1])
        self.assertEqual((result["input_lines"], result["output_lines"]), (6001, 1))
        self.assertEqual(result["skipped_lines"], 1)

    def test_missing_representative_uses_identical_available_copy(self):
        raw = b"common-key\nother-key\n" * 10
        first = self.source("first.txt", raw)
        second = self.source("second.txt", raw)
        original = encoding.raw_records
        def disappear(item, *args):
            with closing(original(item, *args)) as records:
                for number, row in enumerate(records):
                    if str(item[0]) == first and number == 5:
                        raise engine.WordlistSourceMissing(2, "synthetic missing input", first)
                    yield row
        for resumable in (False, True):
            for mode in ("auto", "merge"):
                with patch.object(encoding, "raw_records", disappear), patch.object(resume, "raw_records", disappear):
                    result = self.run_request(self.request(mode, [first, second], resumable, filter_length=True))
                self.assertEqual(self.keys(result), {b"common-key", b"other-key"})
                self.assertEqual(len(result["files"]), 1)
                self.assertEqual([row["path"] for row in result["skipped_sources"]], [first])
                self.assertEqual(result["input_lines"], 20)

    def test_missing_during_file_hashing_skips_only_missing_source(self):
        for resumable in (False, True):
            first = self.source("first.txt", b"common-key\n")
            second = self.source("second.txt", b"common-key\n")
            original = engine._source
            @contextmanager
            def remove_before_open(item):
                if str(item[0]) == first and Path(first).exists():
                    Path(first).unlink()
                with original(item) as stream:
                    yield stream
            with patch.object(engine, "_source", remove_before_open):
                result = self.run_request(self.request("auto", [first, second], resumable))
            self.assertEqual(self.keys(result), {b"common-key"})
            self.assertEqual(len(result["files"]), 1)
            self.assertEqual(result["skipped_sources"][0]["path"], first)

    def test_checkpoint_write_missing_is_not_treated_as_bad_dictionary(self):
        source = self.source("good.txt", b"valid-only\n")
        request = self.request("merge", [source], True, filter_length=True)
        original = Path.open
        def fail_checkpoint(path, *args, **kwargs):
            if path.name == "checkpoint.ready":
                raise FileNotFoundError("synthetic checkpoint output disappeared")
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", fail_checkpoint), self.assertRaises(FileNotFoundError):
            self.run_request(request)

    def test_skipped_sources_stay_excluded_through_recursive_partitions(self):
        raw = b"".join(f"candidate{i:08d}\n".encode() for i in range(100))
        good = self.source("good.txt", raw)
        bad = self.source("bad.txt", raw + b"bad-file-only\n\xff\n")
        with patch.object(engine, "_MAX_RECORDS", 3):
            result = self.run_request(self.request("auto", [bad, good], False, filter_length=True))
        self.assertEqual(self.keys(result), set(raw.splitlines()) | {b"bad-file-only"})
        self.assertEqual(result["output_lines"], 101)
        self.assertEqual(len(result["files"]), 2)

    def test_legacy_checkpoint_upgrades_without_losing_sources(self):
        good = self.source("good.txt", b"valid-only\n" * 6000)
        request = self.request("merge", [good], True, filter_length=True)
        event = Event()
        original = resume.raw_records
        def interrupt(*args):
            with closing(original(*args)) as records:
                for number, row in enumerate(records):
                    if number == 4500:
                        event.set()
                    yield row
        with patch.object(resume, "raw_records", interrupt), self.assertRaises(engine.WordlistCancelled):
            self.run_request(request, event)
        with closing(sqlite3.connect(Path(request.resume_dir) / "progress.sqlite")) as db:
            state = json.loads(db.execute("SELECT value FROM state").fetchone()[0])
            state.pop("source_tracking")
            state.pop("source_baseline")
            db.execute("UPDATE state SET value=?", (json.dumps(state),))
            db.commit()
        result = self.run_request(request)
        self.assertEqual((result["input_lines"], result["output_lines"]), (6000, 1))
        self.assertTrue(result["recovery_note"])
        self.assertEqual(request.inputs, (good,))

    def test_old_preflight_checkpoint_with_omitted_bad_file_rebuilds(self):
        bad = self.source("bad.txt", b"\xff\n")
        good = self.source("good.txt", b"valid-only\n")
        request = self.request("merge", [bad, good], True, filter_length=True)
        stage = Path(request.resume_dir)
        stage.mkdir(parents=True)
        from dataclasses import asdict
        saved = {"owner": stage.name, "request": asdict(request),
                 "sources": [[good, list(engine._signature(Path(good).stat()))]]}
        (stage / "owner.json").write_text(json.dumps(saved), encoding="utf-8")
        result = self.run_request(request)
        self.assertEqual(self.keys(result), {b"valid-only"})
        self.assertEqual(result["line_issues"][bad]["sample_lines"], [1])
        self.assertTrue(result["recovery_note"])

    def test_bom_bad_line_does_not_discard_following_lines_or_final_tail(self):
        import codecs
        for codec, bom, invalid in (("utf-8", codecs.BOM_UTF8, b"\xff"),
                ("utf-16-le", codecs.BOM_UTF16_LE, b"\x00\xd8"),
                ("utf-32-le", codecs.BOM_UTF32_LE, b"\x00\x00\x11\x00")):
            raw = bom + "before-error\n".encode(codec) + invalid + "\nafter-error\nfinal-password".encode(codec)
            source = self.source("marked.txt", raw)
            for resumable in (False, True):
                result = self.run_request(self.request("auto", [source], resumable, filter_length=True))
                self.assertEqual(self.keys(result), {b"before-error", b"after-error", b"final-password"})
                self.assertEqual((result["input_lines"], result["skipped_lines"]), (4, 1))
                self.assertEqual(result["line_issues"][source]["sample_lines"], [2])
                self.assertEqual(Path(source).read_bytes(), raw)

    def test_legacy_decoding_preserves_password_bytes_and_applies_character_filter(self):
        legacy = "中文密码abcd".encode("gb18030")
        source = self.source("legacy.txt", b"before-error\n" + legacy + b"\n\xff\nafter-error\n")
        for resumable in (False, True):
            for chinese in (False, True):
                result = self.run_request(self.request("auto", [source], resumable,
                    filter_length=True, filter_chinese=chinese))
                self.assertEqual(self.keys(result), {b"before-error", b"after-error"} | (set() if chinese else {legacy}))
                self.assertEqual(result["legacy_lines"], 1)
                self.assertEqual(result["skipped_lines"], 1)

    def test_bad_lines_bound_diagnostics_and_never_leak_password_content(self):
        source = self.source("bad-lines.txt", b"\xffsecret\n" * 1000 + b"after-error\n")
        for resumable in (False, True):
            result = self.run_request(self.request("auto", [source], resumable, filter_length=True))
            self.assertEqual(result["skipped_lines"], 1000)
            self.assertEqual(self.keys(result), {b"after-error"})
            self.assertEqual(len(result["line_issues"][source]["sample_lines"]), 10)
            self.assertNotIn("secret", str(result["line_issues"]))

    def test_same_file_resume_keeps_bad_line_count_and_reads_remaining_suffix(self):
        raw = b"\xff\n" + b"valid-password\n" * 5000 + b"\xff\nlast-password"
        source = self.source("resume-lines.txt", raw)
        request = self.request("auto", [source], True, filter_length=True)
        event = Event()
        original = resume.raw_records
        def records(*args):
            with closing(original(*args)) as reader:
                for index, row in enumerate(reader):
                    if index == 4500:
                        event.set()
                    yield row
        with patch.object(resume, "raw_records", records), self.assertRaises(engine.WordlistCancelled):
            self.run_request(request, event)
        result = self.run_request(request)
        self.assertEqual(self.keys(result), {b"valid-password", b"last-password"})
        self.assertEqual(result["skipped_lines"], 2)
        self.assertEqual(result["input_lines"], 5003)
        self.assertEqual(result["line_issues"][source]["sample_lines"], [1, 5002])


if __name__ == "__main__":
    unittest.main()
