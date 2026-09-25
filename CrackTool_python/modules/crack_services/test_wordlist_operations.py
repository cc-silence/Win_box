"""字典后端定向测试：合成字节、强制分区、资源边界与失败清理。"""

from dataclasses import fields, replace
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import random
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import wordlist_operations as engine
from .wordlist_operations import WordlistCancelled, WordlistRequest, run_wordlist_operation


class WordlistOperationsTests(unittest.TestCase):
    """只使用临时目录，不启动界面、外部程序或真实密码任务。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / "results"
        self.event = Event()
        self.progress = []

    def source(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return str(path)

    def request(self, operation="merge", inputs=None, **kwargs):
        if inputs is None:
            inputs = (self.source("default.txt", b"one\none\ntwo\n"),)
        return WordlistRequest(operation, tuple(inputs), output_dir=str(self.output), memory_mb=16, **kwargs)

    def run_request(self, request, callback=None):
        if callback is not None:
            original = engine._Control.report
            def boundary(control, *args, **kwargs):
                control.last = float("-inf")
                return original(control, *args, **kwargs)
            with patch.object(engine._Control, "report", boundary):
                return run_wordlist_operation(request, self.event, callback)
        return run_wordlist_operation(request, self.event, callback or self.progress.append)

    def records(self, result):
        data = Path(result["files"][0]).read_bytes()
        self.assertTrue(not data or data.endswith(b"\n"))
        if data.startswith(engine._UTF8_BOM):
            data = data[3:]
        return [row[:-1] if row.endswith(b"\r") else row for row in data[:-1].split(b"\n")] if data else []

    def assert_clean(self):
        self.assertFalse(list(self.output.glob(".wordlist-*")))
        self.assertFalse(list(self.output.glob("wordlist-*")))

    def test_frozen_api_and_unique_publication(self):
        self.assertEqual([field.name for field in fields(WordlistRequest)], [
            "operation", "inputs", "output_dir", "memory_mb",
            "split_mode", "split_value", "timeout_seconds", "target", "targets",
            "compare_inner_dedup", "dedup_prefer_large", "performance", "filter_length", "min_length",
            "max_length", "filter_chinese", "resume_dir", "save_removed"])
        request = self.request()
        first, second = self.run_request(request), self.run_request(request)
        self.assertEqual(set(first), {"output_dir", "files", "input_lines", "output_lines",
                                     "removed_lines", "elapsed_seconds", "input_bytes",
                                     "duplicate_files", "skipped_input_bytes", "hashed_input_bytes",
                                     "verified_input_bytes", "skipped_lines"})
        self.assertNotEqual(first["output_dir"], second["output_dir"])
        self.assertEqual((first["input_lines"], first["output_lines"], first["removed_lines"]), (3, 2, 1))
        self.assertEqual(first["input_bytes"], 12)
        self.assertGreaterEqual(first["elapsed_seconds"], 0)
        self.assertEqual(set(self.records(first)), {b"one", b"two"})
        self.assertFalse(list(self.output.glob(".wordlist-*")))

    def test_dedup_output_names_preserve_sources_and_separate_collisions(self):
        (self.root / "other").mkdir()
        first = self.source("原始字典.dic", b"first\n")
        second = self.source("other/原始字典.dic", b"second\n")
        named = self.source("原始字典 (2).dic", b"third\n")
        inputs = (first, second, named)
        original = [Path(path).read_bytes() for path in inputs]
        result = self.run_request(self.request("auto", inputs=inputs))
        self.assertEqual([Path(path).name for path in result["files"]],
                         ["去重_原始字典.dic", "去重_原始字典 (2).dic", "去重_原始字典 (2) (2).dic"])
        self.assertEqual([Path(path).read_bytes() for path in result["files"]], original)
        single = self.run_request(self.request(inputs=(first,)))
        self.assertEqual(Path(single["files"][0]).name, "去重_原始字典.dic")
        merged = self.run_request(self.request(inputs=inputs))
        self.assertEqual(Path(merged["files"][0]).name, "去重_合并字典.txt")
        self.assertEqual(set(self.records(merged)), {b"first", b"second", b"third"})
        self.assertEqual([Path(path).read_bytes() for path in inputs], original)

    def test_concatenate_uses_dated_chinese_filename_and_keeps_duplicates(self):
        from datetime import date
        first = self.source("first.txt", b"same")
        second = self.source("second.txt", b"same\nlast\n")
        with patch.object(engine, "date") as clock:
            clock.today.return_value = date(2026, 9, 13)
            result = self.run_request(self.request("concatenate", (first, second)))
        self.assertEqual(Path(result["files"][0]).name, "合并_20260913.txt")
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"same\nsame\nlast\n")

    def test_binary_bom_whitespace_empty_and_unterminated_cr(self):
        a = self.source("a.txt", b"A\r\n a \n\n\x00\xff\nlast\r")
        b = self.source("b.txt", b"\xef\xbb\xbfA\n a \r\n\r\na\n\xef\xbb\xbfinside\n")
        originals = [Path(p).read_bytes() for p in (a, b)]
        result = self.run_request(self.request(inputs=(a, b)))
        self.assertEqual(set(self.records(result)), {b"A", b" a ", b"", b"\x00\xff", b"last\r", b"a", b"\xef\xbb\xbfinside"})
        self.assertEqual((result["input_lines"], result["output_lines"], result["removed_lines"]), (10, 7, 3))
        self.assertEqual(originals, [Path(p).read_bytes() for p in (a, b)])
        result = self.run_request(self.request("auto", (a, b)))
        expected = [{b"A", b" a ", b"", b"\x00\xff", b"last\r"},
                    {b"A", b" a ", b"", b"a", b"\xef\xbb\xbfinside"}]
        first, second = sorted(range(2), key=lambda i: -Path((a, b)[i]).stat().st_size)
        expected[second] -= expected[first]
        for path, rows in zip(result["files"], expected):
            self.assertEqual(set(self.records({"files": [path]})), rows)

    def test_auto_large_priority_ties_self_duplicates_empty_and_no_overwrite(self):
        inputs = tuple(self.source(name, data) for name, data in (
            ("large.txt", b"x\nx\ny\n\nz\n"), ("tie-first.txt", b"x\nx\n"),
            ("tie-second.txt", b"x\ny\n"), ("small.txt", b"\n"),
            ("empty.txt", b""), ("overlap.txt", b"x\nx\nx\n")))
        originals = [Path(path).read_bytes() for path in inputs]
        request = self.request("auto", inputs)
        first = self.run_request(request)
        second = self.run_request(request)
        self.assertNotEqual(first["output_dir"], second["output_dir"])
        expected = [{b"x", b"y", b"z", b""}, set(), set(), set(), set(), set()]
        for source, path, rows in zip(inputs, first["files"], expected):
            self.assertIn(Path(source).stem, Path(path).name)
            actual = self.records({"files": [path]})
            self.assertEqual(set(actual), rows)
            self.assertEqual(len(actual), len(rows))
        self.assertEqual(len(first["files"]), len(inputs))
        self.assertEqual(originals, [Path(path).read_bytes() for path in inputs])
        self.assertEqual((first["input_lines"], first["output_lines"], first["removed_lines"]), (13, 4, 9))

    def test_random_reference_with_forced_recursive_spill(self):
        rng = random.Random(923)
        pool = [f"record-{n:04d}".encode() for n in range(500)] + [b"", b" ", b"\xff", b"\x00\t|:", b"Case", b"case"]
        rows_by_file, paths = [], []
        for index in range(24):
            rows = [rng.choice(pool) for _ in range(rng.randrange(40, 160))]
            rows += [f"only-{index}-{n}".encode() for n in range(8)]
            rows_by_file.append(rows)
            paths.append(self.source(f"random-{index}.txt", b"" +
                                     (b"\r\n" if index % 3 else b"\n").join(rows) + b"\n"))
        expected, seen = [set() for _ in paths], set()
        for index in sorted(range(len(paths)), key=lambda i: -Path(paths[i]).stat().st_size):
            expected[index] = set(rows_by_file[index]) - seen
            seen.update(rows_by_file[index])
        for operation in ("auto", "merge"):
            with self.subTest(operation=operation), patch.object(engine, "_MAX_RECORDS", 4), patch.object(engine, "_partition", wraps=engine._partition) as partition:
                result = self.run_request(self.request(operation, paths))
            wanted = expected if operation == "auto" else [seen]
            self.assertEqual(len(result["files"]), len(wanted))
            for path, rows in zip(result["files"], wanted):
                actual = self.records({"files": [path]})
                self.assertEqual(set(actual), rows)
                self.assertEqual(len(actual), len(rows))
            self.assertEqual(result["input_lines"], sum(map(len, rows_by_file)))
            self.assertEqual(result["output_lines"], len(seen))
            self.assertGreater(partition.call_count, 1)

    def test_skew_rehash_and_all_duplicates_fit_without_recursion(self):
        original = engine._bucket
        source = self.source("skew.txt", b"".join(f"row-{n}\n".encode() for n in range(200)))
        with patch.object(engine, "_MAX_RECORDS", 8), patch.object(engine, "_bucket", side_effect=lambda record, depth: 0 if depth < 2 else original(record, depth)):
            result = self.run_request(self.request(inputs=(source,)))
        self.assertEqual(len(self.records(result)), 200)
        source = self.source("duplicates.txt", b"same\n" * 20000)
        with patch.object(engine, "_MAX_RECORDS", 1), patch.object(engine, "_bucket", return_value=0), patch.object(engine, "_partition", wraps=engine._partition) as partition:
            result = self.run_request(self.request(inputs=(source,)))
        self.assertEqual(self.records(result), [b"same"])
        self.assertEqual(partition.call_count, 1)
        self.assertEqual(result["removed_lines"], 19999)

    def test_hash_collisions_are_not_equality(self):
        source = self.source("collision.txt", b"a\nb\nc\na\n")
        with patch.object(engine, "_bucket", return_value=0):
            result = self.run_request(self.request(inputs=(source,)))
        self.assertEqual(set(self.records(result)), {b"a", b"b", b"c"})

    def test_file_duplicates_skip_parsing_and_keep_auto_priority_and_statistics(self):
        paths = tuple(self.source(str(i), raw) for i, raw in enumerate(
            (b"x\nx\n", b"x\ny\nx\n", b"x\nx\n", b"x\ny\nx\n")))
        original = engine._records
        for mode in ("merge", "auto"):
            with patch.object(engine, "_records", wraps=original) as parser:
                result = self.run_request(self.request(mode, paths))
            self.assertEqual(parser.call_count, 2)
            self.assertEqual({str(call.args[0][0]) for call in parser.call_args_list}, set(paths[:2]))
            self.assertEqual((result["input_lines"], result["input_bytes"], result["removed_lines"]), (10, 20, 8))
            self.assertEqual((result["duplicate_files"], result["skipped_input_bytes"],
                              result["hashed_input_bytes"], result["verified_input_bytes"]), (2, 10, 20, 20))
            if mode == "auto":
                self.assertEqual([set(self.records({"files": [p]})) for p in result["files"]],
                                 [set(), {b"x", b"y"}, set(), set()])
                self.assertEqual([Path(p).name for p in result["files"]],
                                 [f"去重_{Path(source).name}" for source in paths])

    def test_file_hash_candidates_and_collision_buckets(self):
        from . import wordlist_sources
        paths = tuple(self.source(str(i), raw) for i, raw in enumerate(
            (b"a\n", b"b\n", b"b\n", b"a\n", b"unique-size\n")))
        fake = SimpleNamespace(update=lambda block: None, digest=lambda: b"collision")
        with patch.object(wordlist_sources.hashlib, "sha256", return_value=fake) as digest:
            result = self.run_request(self.request("auto", paths))
        self.assertEqual(digest.call_count, 4)
        self.assertEqual(result["duplicate_files"], 2)
        self.assertEqual([set(self.records({"files": [p]})) for p in result["files"]],
                         [{b"a"}, {b"b"}, set(), set(), {b"unique-size"}])
        with patch.object(wordlist_sources.hashlib, "sha256", wraps=wordlist_sources.hashlib.sha256) as digest:
            result = self.run_request(self.request(inputs=paths[:2]))
        self.assertEqual(digest.call_count, 2)
        self.assertEqual(result["duplicate_files"], 0)
        self.assertEqual(result["verified_input_bytes"], 0)
        with patch.object(wordlist_sources.hashlib, "sha256", side_effect=AssertionError("singleton hashed")):
            self.run_request(self.request(inputs=(paths[0], paths[-1])))

    def test_file_duplicates_unicode_binary_empty_and_invalid_encoding(self):
        import codecs
        cases = [b"", b"\n\n", b"\x00\xff\nlast\r", codecs.BOM_UTF8,
                 codecs.BOM_UTF8 + "\u4e2d\r\n\nlast\r".encode()]
        for bom, encoding in ((codecs.BOM_UTF16_LE, "utf-16-le"),
                              (codecs.BOM_UTF16_BE, "utf-16-be"),
                              (codecs.BOM_UTF32_LE, "utf-32-le"),
                              (codecs.BOM_UTF32_BE, "utf-32-be")):
            cases.append(bom + "\u4e2d\r\n\nlast\r".encode(encoding))
        for raw in cases:
            paths = tuple(self.source(str(i), raw) for i in range(3))
            baseline = self.run_request(self.request(inputs=paths[:1]))
            for mode in ("merge", "auto"):
                result = self.run_request(self.request(mode, paths))
                self.assertEqual(result["input_lines"], baseline["input_lines"] * 3)
                self.assertEqual(result["input_bytes"], len(raw) * 3)
                self.assertEqual(result["duplicate_files"], 2)
                self.assertEqual(set(self.records(result)), set(self.records(baseline)))
                if mode == "auto":
                    self.assertEqual([Path(p).read_bytes() for p in result["files"][1:]], [b"", b""])
        self.output = self.root / "invalid-results"
        paths = tuple(self.source(str(i), codecs.BOM_UTF16_LE + b"x") for i in range(2))
        for mode in ("merge", "auto"):
            result = self.run_request(self.request(mode, paths))
            self.assertTrue(result["files"])
            self.assertEqual(result["output_lines"], 0)
            self.assertEqual(result["skipped_lines"], 2)
            self.assertFalse(result.get("skipped_sources"))
            self.assertFalse(list(self.output.glob(".wordlist-*")))

    def test_file_prepass_not_used_by_other_modes(self):
        from . import wordlist_sources
        paths = tuple(self.source(str(i), b"a\na\n") for i in range(2))
        target = self.source("target", b"a\nb\nb\n")
        with patch.object(wordlist_sources, "unique_sources", side_effect=AssertionError("unexpected prepass")):
            merged = self.run_request(self.request("concatenate", paths))
            self.assertEqual(Path(merged["files"][0]).read_bytes(), b"a\na\na\na\n")
            self.run_request(self.request("split", paths))
        # 对比去重两侧各自文件级预检：参考侧与目标侧各一次，字节相同文件只读一次。
        with patch.object(wordlist_sources, "unique_sources",
                          wraps=wordlist_sources.unique_sources) as prepass:
            compared = self.run_request(self.request("compare", paths, target=target))
            self.assertEqual(Path(compared["files"][0]).read_bytes(), b"b\nb\n")
            self.assertEqual(prepass.call_count, 2)
            self.assertEqual(compared["duplicate_files"], 1)

    def test_file_hash_cancel_timeout_and_mutation_cleanup(self):
        from . import wordlist_sources
        raw = b"a\n" * engine._CHUNK
        paths = tuple(self.source(str(i), raw) for i in range(2))
        real_sha = wordlist_sources.hashlib.sha256
        for failure in ("cancel", "timeout", "mutation"):
            self.event.clear()
            clock = [100.0]
            changed = []
            def factory():
                digest = real_sha()
                def update(block):
                    digest.update(block)
                    if failure == "cancel":
                        self.event.set()
                    elif failure == "timeout":
                        clock[0] += 2
                    elif not changed:
                        changed.append(True)
                        with Path(paths[0]).open("ab") as stream:
                            stream.write(b"changed\n")
                return SimpleNamespace(update=update, digest=digest.digest)
            expected = {"cancel": WordlistCancelled, "timeout": TimeoutError, "mutation": ValueError}[failure]
            with patch.object(wordlist_sources.hashlib, "sha256", side_effect=factory), \
                    patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]), self.assertRaises(expected):
                self.run_request(self.request(inputs=paths, timeout_seconds=1))
            self.assert_clean()

    def test_skipped_source_still_validated_before_publication(self):
        paths = tuple(self.source(str(i), b"same\n") for i in range(2))
        def change(payload):
            if payload["phase"] == "完成":
                Path(paths[1]).write_bytes(b"changed\n")
        with self.assertRaisesRegex(ValueError, "变化"):
            self.run_request(self.request(inputs=paths), change)
        self.assert_clean()

    def test_file_prepass_read_errors_and_comparison_interruptions_clean(self):
        raw = b"a\n" * engine._CHUNK
        original = engine._source
        for phase in ("hash", "compare"):
            failures = ("read",) if phase == "hash" else ("read", "cancel", "timeout", "mutation")
            for failure in failures:
                with self.subTest(phase=phase, failure=failure):
                    paths = tuple(self.source(str(i), raw) for i in range(2))
                    self.event.clear()
                    clock, opens, reads = [100.0], [0], []
                    @contextmanager
                    def source(item):
                        with original(item) as stream:
                            opens[0] += 1
                            active = opens[0] == (1 if phase == "hash" else 3)
                            def read(size):
                                self.assertLessEqual(size, engine._CHUNK)
                                if active and not reads:
                                    reads.append(size)
                                    if failure == "read":
                                        raise OSError(errno.EIO, "synthetic source read error")
                                    if failure == "cancel":
                                        self.event.set()
                                    elif failure == "timeout":
                                        clock[0] += 2
                                    else:
                                        with Path(paths[1]).open("ab") as changed:
                                            changed.write(b"changed\n")
                                return stream.read(size)
                            yield SimpleNamespace(read=read, peek=stream.peek)
                    expected = {"read": OSError, "cancel": WordlistCancelled,
                                "timeout": TimeoutError, "mutation": ValueError}[failure]
                    with patch.object(engine, "_source", source), \
                            patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]), \
                            self.assertRaises(expected):
                        self.run_request(self.request(inputs=paths, timeout_seconds=1))
                    self.assertEqual(reads, [engine._CHUNK])
                    self.assert_clean()

    def test_file_hash_start_rejects_changed_candidate(self):
        from . import wordlist_sources
        paths = tuple(self.source(str(i), b"same\n") for i in range(2))
        original = wordlist_sources.hashlib.sha256
        def digest():
            Path(paths[0]).write_bytes(b"changed\n")
            return original()
        with patch.object(wordlist_sources.hashlib, "sha256", side_effect=digest), \
                self.assertRaisesRegex(ValueError, "变化"):
            self.run_request(self.request(inputs=paths))
        self.assert_clean()

    def test_file_prepass_has_no_cross_job_cache(self):
        paths = tuple(self.source(str(i), b"a\n") for i in range(2))
        first = self.run_request(self.request(inputs=paths))
        Path(paths[1]).write_bytes(b"b\n")
        second = self.run_request(self.request(inputs=paths))
        self.assertEqual(first["duplicate_files"], 1)
        self.assertEqual(second["duplicate_files"], 0)
        self.assertEqual(set(self.records(second)), {b"a", b"b"})

    def test_repeated_dedup_preserves_literal_cr_and_relocated_boms(self):
        cases = ((b"x\nx\r", {b"x", b"x\r"}),
                 (b"z\n\xef\xbb\xbfinside\ninside\na\r\r\nb\r", {b"z", b"\xef\xbb\xbfinside", b"inside", b"a\r", b"b\r"}),
                 (b"z\n\xff\xfekey\n\x00\x00\xfe\xffkey\n\xff\xfe\x00\x00key\n", {b"z", b"\xff\xfekey", b"\x00\x00\xfe\xffkey", b"\xff\xfe\x00\x00key"}),
                 (engine._UTF8_BOM * 2 + b"inside\n", {engine._UTF8_BOM + b"inside"}))
        for raw, expected in cases:
            path = self.source("roundtrip.txt", raw)
            for repeat in range(3):
                # 强制带头内容先处理；参考解析只移除单个文件头和标准行结尾。
                with patch.object(engine, "_bucket", side_effect=lambda row, depth: int(row.startswith((b"\xef", b"\xff", b"\x00")))):
                    result = self.run_request(self.request(inputs=(path,)))
                rows = self.records(result)
                self.assertEqual(set(rows), expected)
                self.assertEqual(len(rows), len(expected))
                path = result["files"][0]

    def test_all_ambiguous_binary_output_fails_before_publication(self):
        reference = self.source("larger.txt", b"z\n" * 20)
        source = self.source("ambiguous.txt", b"z\n\xff\xfekey\n")
        with self.assertRaisesRegex(ValueError, "BOM"):
            self.run_request(self.request("auto", (source, reference)))
        self.assertEqual(Path(source).read_bytes(), b"z\n\xff\xfekey\n")
        self.assert_clean()

    def test_priority_ties_keep_first_input(self):
        paths = (self.source("first", b"same\na\n"), self.source("second", b"same\nb\n"))
        result = self.run_request(self.request("auto", paths))
        self.assertEqual([set(self.records({"files": [p]})) for p in result["files"]],
                         [{b"same", b"a"}, {b"b"}])

    def test_global_throttle_cannot_be_bypassed_by_forced_phase_changes(self):
        with patch.object(engine.time, "monotonic", return_value=100.0):
            control = engine._Control(self.request(), self.event, self.progress.append)
            for index in range(1000):
                control.report(f"phase-{index}", force=True)
                control.report("partition", force=True)
            control.report("完成", force=True)
        self.assertEqual(len(self.progress), 2)

    def test_persistent_skew_fails_explicitly_and_cleans(self):
        with patch.object(engine, "_MAX_RECORDS", 1), patch.object(engine, "_MAX_DEPTH", 3), patch.object(engine, "_bucket", return_value=0):
            with self.assertRaisesRegex(ValueError, "memory_mb"):
                self.run_request(self.request())
        self.assert_clean()

    def test_byte_budget_spills_long_unique_records(self):
        rows = [bytes([65 + n]) * (512 * 1024) for n in range(10)]
        source = self.source("long.txt", b"\n".join(rows))
        original = engine._bucket
        with patch.object(engine, "_bucket", side_effect=lambda record, depth: 0 if depth == 0 else original(record, depth)), patch.object(engine, "_partition", wraps=engine._partition) as partition:
            result = self.run_request(self.request(inputs=(source,)))
        self.assertEqual(set(self.records(result)), set(rows))
        self.assertGreater(partition.call_count, 1)

    def test_dedup_limit_accepts_boundary_and_rejects_larger(self):
        source = self.source("limit.txt", b"x" * engine._MAX_LINE + b"\r\n")
        for mode in ("merge", "auto"):
            result = self.run_request(self.request(mode, (source,)))
            self.assertEqual(self.records(result), [b"x" * engine._MAX_LINE])
        self.output = self.root / "bad-results"
        source = self.source("too-long.txt", b"x" * (engine._MAX_LINE + 1) + b"\n")
        for mode in ("merge", "auto"):
            with self.assertRaisesRegex(ValueError, "1 MiB"):
                self.run_request(self.request(mode, (source,)))
            self.assert_clean()

    def test_empty_and_bom_only_dedup(self):
        inputs = (self.source("empty.txt", b""), self.source("bom.txt", engine._UTF8_BOM))
        result = self.run_request(self.request(inputs=inputs))
        self.assertEqual(self.records(result), [])
        self.assertEqual(result["input_lines"], 0)
        result = self.run_request(self.request("auto", inputs))
        self.assertEqual(result["output_lines"], 0)
        self.assertEqual([Path(path).read_bytes() for path in result["files"]], [b"", b""])

    def test_split_parts_line_balance_and_exact_reassembly_per_input(self):
        raw = engine._UTF8_BOM + b"first\r\n\n" + b"x" * (engine._CHUNK * 2) + b"\nlast\r"
        inputs = (self.source("first.txt", raw), self.source("second.txt", b"a\nb\nc\nd\ne\n"))
        result = self.run_request(self.request("split", inputs, split_value=3))
        for source in inputs:
            paths = [Path(p) for p in result["files"] if Path(p).name.startswith(f"{Path(source).stem}_拆分_")]
            self.assertEqual([p.name for p in paths],
                             [f"{Path(source).stem}_拆分_{n}.txt" for n in (1, 2, 3)])
            pieces = [p.read_bytes() for p in paths]
            self.assertEqual(b"".join(pieces), Path(source).read_bytes())
            line_counts = [p.count(b"\n") + int(not p.endswith(b"\n")) for p in pieces]
            self.assertLessEqual(max(line_counts) - min(line_counts), 1)
            self.assertEqual(len(pieces), 3)
        self.assertEqual((result["input_lines"], result["output_lines"], result["removed_lines"]), (9, 9, 0))

    def test_split_same_named_sources_do_not_overwrite_parts(self):
        (self.root / "other").mkdir()
        first = self.source("字典.wordlist", b"one\ntwo\n")
        second = self.source("other/字典.wordlist", b"three\nfour\n")
        result = self.run_request(self.request("split", (first, second), split_value=2))
        self.assertEqual([Path(p).name for p in result["files"]], [
            "字典_拆分_1.wordlist", "字典_拆分_2.wordlist",
            "字典_拆分_1 (2).wordlist", "字典_拆分_2 (2).wordlist"])
        self.assertEqual([Path(p).read_bytes() for p in result["files"]],
                         [b"one\n", b"two\n", b"three\n", b"four\n"])

    def test_split_more_parts_than_lines_and_empty(self):
        inputs = (self.source("empty.txt", b""), self.source("two.txt", b"a\nb"))
        result = self.run_request(self.request("split", inputs, split_value=10000))
        self.assertEqual([Path(p).read_bytes() for p in result["files"]], [b"a\n", b"b"])
        self.assertEqual(len(result["files"]), 2)
        for mode in ("parts", "size"):
            result = self.run_request(self.request("split", (inputs[0],), split_mode=mode))
            self.assertEqual(result["files"], [])
            self.assertEqual(result["input_lines"], 0)

    def test_split_size_cap_complete_lines_and_arbitrary_huge_line(self):
        huge = b"z" * (2 * engine._MAX_LINE + 7)
        raw = engine._UTF8_BOM + b"a\r\n\n123\n" + huge + b"\nend"
        source = self.source("huge.txt", raw)
        result = self.run_request(self.request("split", (source,), split_mode="size", split_value=8))
        pieces = [Path(p).read_bytes() for p in result["files"]]
        self.assertEqual(b"".join(pieces), raw)
        for piece in pieces:
            self.assertTrue(len(piece) <= 8 or piece == huge + b"\n")
        self.assertTrue(all(piece.endswith(b"\n") for piece in pieces[:-1]))
        self.assertEqual(result["input_lines"], 5)

    def test_split_fragment_boundary_and_bom_only(self):
        for index, raw in enumerate((b"x" * engine._CHUNK, b"x" * (engine._CHUNK - 1) + b"\n", engine._UTF8_BOM)):
            for mode in ("parts", "size"):
                with self.subTest(index=index, mode=mode):
                    source = self.source(f"boundary-{index}.txt", raw)
                    result = self.run_request(self.request("split", (source,), split_mode=mode, split_value=2))
                    self.assertEqual(len(result["files"]), 1)
                    self.assertEqual(Path(result["files"][0]).read_bytes(), raw)
                    self.assertEqual(result["input_lines"], 1)

    def test_invalid_requests_boms_aliases_and_nonregular_inputs(self):
        request = self.request()
        invalid = [replace(request, operation="unknown"), replace(request, inputs=()),
                   replace(request, memory_mb=1), replace(request, output_dir=""),
                   replace(request, timeout_seconds=0), replace(request, timeout_seconds=float("inf")),
                   replace(request, operation="split", split_value=10001),
                   replace(request, operation="split", split_mode="bytes"),
                   replace(request, operation="split", split_value=True),
                   replace(request, inputs=(str(self.root),)),
                   replace(request, inputs=request.inputs * 2),
                    replace(request, operation="difference")]
        for item in invalid:
            with self.subTest(request=item), self.assertRaises((ValueError, OSError)):
                self.run_request(item)
        for index, bom in enumerate((b"\xff\xfe", b"\xfe\xff", b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
            source = self.source(f"bom-{index}.txt", bom + b"x")
            for operation in ("merge", "auto", "split"):
                with self.subTest(bom=bom, operation=operation):
                    if operation == "split":
                        with self.assertRaisesRegex(ValueError, "编码无效"):
                            self.run_request(self.request(operation, (source,)))
                    else:
                        result = self.run_request(self.request(operation, (source,)))
                        self.assertEqual(result["output_lines"], 0)
                        self.assertEqual(result["skipped_lines"], 1)
        self.assertFalse(list(self.output.glob(".wordlist-*")))

    def test_hardlink_identity_is_rejected(self):
        source = self.source("original.txt", b"a\n")
        alias = self.root / "alias.txt"
        os.link(source, alias)
        with self.assertRaisesRegex(ValueError, "身份重复"):
            self.run_request(self.request(inputs=(source, str(alias))))
        self.assert_clean()

    def test_symlink_input_and_output_are_rejected(self):
        source = self.source("original.txt", b"a\n")
        alias = self.root / "alias.txt"
        try:
            alias.symlink_to(source)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        with self.assertRaisesRegex(ValueError, "链接"):
            self.run_request(self.request(inputs=(str(alias),)))
        directory = self.root / "directory-link"
        directory.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "链接"):
            self.run_request(replace(self.request(inputs=(source,)), output_dir=str(directory / "out")))

    def test_windows_reparse_attribute_rejected_without_link_privilege(self):
        source = self.source("reparse.txt", b"a\n")
        original = Path.lstat
        def reparse(path, *args, **kwargs):
            info = original(path, *args, **kwargs)
            if path == Path(source):
                return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
            return info
        with patch.object(Path, "lstat", reparse), self.assertRaisesRegex(ValueError, "重解析点"):
            self.run_request(self.request(inputs=(source,)))
        self.assert_clean()

    def test_split_size_file_count_limit_is_explicit_and_cleans(self):
        source = self.source("many-lines.txt", b"a\nb\nc\nd\n")
        with patch.object(engine, "_MAX_PARTS", 3), self.assertRaisesRegex(ValueError, "分片"):
            self.run_request(self.request("split", (source,), split_mode="size", split_value=1))
        self.assert_clean()

    def test_cancellation_inside_huge_split_line_is_chunk_bounded(self):
        source = self.source("long-cancel.txt", b"x" * (engine._CHUNK * 10))
        from . import wordlist_split
        original = wordlist_split.blocks
        seen = []
        def fragments(stream, control, chunk, encoding):
            for fragment in original(stream, control, chunk, encoding):
                seen.append(len(fragment))
                yield fragment
                self.event.set()
        with patch.object(wordlist_split, "blocks", fragments), self.assertRaises(WordlistCancelled):
            self.run_request(self.request("split", (source,), split_mode="size", split_value=10))
        self.assertEqual(seen, [engine._CHUNK])
        self.assert_clean()

    def test_cancel_before_start_and_during_owned_staging(self):
        request = self.request()
        self.event.set()
        with self.assertRaises(WordlistCancelled):
            self.run_request(request)
        self.assert_clean()
        self.event.clear()
        self.output.mkdir(exist_ok=True)
        marker = self.output / "unrelated.txt"
        marker.write_bytes(b"keep")
        for phase, operation in [(phase, mode) for mode in ("merge", "auto")
                                 for phase in ("准备输出", "哈希分区", "精确去重", "写入结果", "完成")] + [("拆分文件", "split")]:
            self.event.clear()
            def cancel(payload):
                if payload["phase"] == phase:
                    self.event.set()
            item = replace(request, operation=operation)
            with self.subTest(phase=phase), self.assertRaises(WordlistCancelled):
                self.run_request(item, cancel)
            self.assert_clean()
            self.assertEqual(marker.read_bytes(), b"keep")

    def test_timeout_during_staging_cleans(self):
        clock = [100.0]
        def callback(payload):
            if payload["phase"] == "哈希分区":
                clock[0] += 2
        with patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]):
            with self.assertRaises(TimeoutError):
                self.run_request(self.request(timeout_seconds=1), callback)
        self.assert_clean()

    def test_write_and_publication_errors_cleanup(self):
        original = Path.open
        def fail_write(path, *args, **kwargs):
            if path.name == "去重_default.txt":
                raise OSError(errno.ENOSPC, "synthetic disk full")
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", fail_write), self.assertRaises(OSError):
            self.run_request(self.request())
        self.assert_clean()
        with patch.object(Path, "rename", side_effect=PermissionError("synthetic publish error")), self.assertRaises(PermissionError):
            self.run_request(self.request())
        self.assert_clean()

    def test_callback_failure_and_source_change_cleanup(self):
        def broken(payload):
            if payload["phase"] == "完成":
                raise RuntimeError("synthetic callback failure")
        with self.assertRaises(RuntimeError):
            self.run_request(self.request(), broken)
        self.assert_clean()
        source = self.source("changing.txt", b"first\nsecond\n")
        def change(payload):
            if payload["phase"] == "哈希分区":
                Path(source).write_bytes(b"changed\n")
        with self.assertRaisesRegex(ValueError, "变化"):
            self.run_request(self.request(inputs=(source,)), change)
        self.assert_clean()
        def change_before_publish(payload):
            if payload["phase"] == "完成":
                Path(source).write_bytes(b"changed after reading\n")
        for mode in ("merge", "auto"):
            Path(source).write_bytes(b"original\n")
            with self.assertRaisesRegex(ValueError, "变化"):
                self.run_request(self.request(mode, (source,)), change_before_publish)
            self.assert_clean()

    def test_auto_priority_frozen_before_partition_and_duplicate_basenames(self):
        first = self.source("same.txt", b"one\none\n")
        other = self.root / "other"
        other.mkdir()
        second = other / "same.txt"
        second.write_bytes(b"one\n")
        result = self.run_request(self.request("auto", (first, str(second))))
        self.assertEqual([Path(path).read_bytes() for path in result["files"]], [b"one\n", b""])
        self.assertEqual(len(set(result["files"])), 2)
        self.output = self.root / "changed-output"
        def change_after_validation(payload):
            if payload["phase"] == "检查磁盘":
                second.write_bytes(b"one\ntwo\nthree\n")
        with self.assertRaisesRegex(ValueError, "变化"):
            self.run_request(self.request("auto", (first, str(second))), change_after_validation)
        self.assert_clean()

    def test_spilled_records_preserve_binary_origin_and_reject_truncation(self):
        folder = self.root / "spool"
        folder.mkdir()
        control = engine._Control(self.request(), self.event, None)
        records = [(300, b"\x00\xff\t:|\r"), (2 ** 32, b""), (0, b"A\x00B")]
        with patch.object(engine, "_bucket", return_value=0):
            paths = engine._partition(iter(records), folder, 0, control)
        self.assertEqual(list(engine._spool_records(paths[0], control)), records)
        for data in (b"\x00", engine._HEADER.pack(0, 4) + b"x", engine._HEADER.pack(0, engine._MAX_LINE + 1)):
            paths[0].write_bytes(data)
            with self.assertRaises(ValueError):
                list(engine._spool_records(paths[0], control))

    def test_progress_throttled_private_and_disk_advisory(self):
        secret = b"synthetic-private-record"
        source = self.source("private.txt", (secret + b"\n") * 1000)
        usage = type("Usage", (), {"free": 1})()
        with patch.object(engine.time, "monotonic", return_value=100.0), patch.object(engine.shutil, "disk_usage", return_value=usage):
            result = self.run_request(self.request(inputs=(source,)))
        self.assertEqual(result["output_lines"], 1)
        self.assertLess(len(self.progress), 20)
        self.assertEqual(self.progress[-1]["phase"], "完成")
        self.assertEqual(len(self.progress), 2)
        for item in self.progress:
            self.assertEqual(set(item), {"phase", "current", "total", "detail"})
            self.assertIs(type(item["current"]), int)
            self.assertIs(type(item["total"]), int)
            self.assertNotIn(secret.decode(), str(item))


if __name__ == "__main__":
    unittest.main()
