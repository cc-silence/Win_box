"""跨编码精确结果、合并行边界、严格失败及块拆分的独立参考测试。"""

import codecs
from contextlib import contextmanager
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from . import wordlist_operations as engine
from .wordlist_encoding import BOMS


class UnicodeWordlistTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.event = Event()

    def source(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return str(path)

    def run_task(self, mode, paths, **options):
        return engine.run_wordlist_operation(engine.WordlistRequest(mode, tuple(paths),
            output_dir=str(self.root / "out"), memory_mb=16, **options), self.event, None)

    def output_rows(self, path):
        data = Path(path).read_bytes()
        if data.startswith(codecs.BOM_UTF8):
            data = data[3:]
        return [row[:-1] if row.endswith(b"\r") else row for row in data[:-1].split(b"\n")] if data else []

    def test_mixed_encodings_canonical_equality_collision_and_ownership(self):
        text = "Case\r\ncase\n \r\n\n密碼😀\nlast\r"
        rows = {b"Case", b"case", b" ", b"", "密碼😀".encode(), b"last\r"}
        paths = [self.source(str(i), bom + text.encode(encoding)) for i, (bom, encoding, _) in enumerate(BOMS)]
        paths.append(self.source("raw", text.encode()))
        originals = [Path(p).read_bytes() for p in paths]
        with patch.object(engine, "_bucket", return_value=0):
            result = self.run_task("merge", paths)
            actual = self.output_rows(result["files"][0])
            self.assertEqual(set(actual), rows)
            self.assertEqual(len(actual), len(rows))
            result = self.run_task("auto", paths)
        winner = max(range(len(paths)), key=lambda i: len(originals[i]))
        for i, path in enumerate(result["files"]):
            raw = Path(path).read_bytes()
            self.assertEqual(set(self.output_rows(path)), rows if i == winner else set())
        self.assertEqual(originals, [Path(p).read_bytes() for p in paths])
        merged = self.run_task("concatenate", paths)
        expected = (text + "\r\n").encode() * len(paths)
        self.assertEqual(Path(merged["files"][0]).read_bytes(), expected)

    def test_compare_original_encoding_bom_newlines_duplicate_survivors(self):
        reference = self.source("a", codecs.BOM_UTF32_BE + "remove\n密碼😀\n".encode("utf-32-be"))
        for bom, encoding, _ in BOMS:
            raw = bom + "keep\r\nremove\nkeep\n密碼😀\r\n \n\nlast\r".encode(encoding)
            target = self.source("b", raw)
            with patch.object(engine, "_bucket", return_value=0):
                result = self.run_task("compare", [reference], target=target)
            self.assertEqual(Path(result["files"][0]).read_bytes(), bom + "keep\r\nkeep\n \n\nlast\r".encode(encoding))
            self.assertEqual(Path(target).read_bytes(), raw)
            self.assertEqual(result["removed_lines"], 2)

    def test_concatenate_leading_content_bom_is_not_lost_on_second_read(self):
        source = self.source("marked", codecs.BOM_UTF16_LE + "\ufeffinside\ninside\n".encode("utf-16-le"))
        result = self.run_task("concatenate", [source])
        expected = codecs.BOM_UTF8 * 2 + b"inside\ninside\n"
        self.assertEqual(Path(result["files"][0]).read_bytes(), expected)
        again = self.run_task("concatenate", result["files"])
        self.assertEqual(Path(again["files"][0]).read_bytes(), expected)

    def test_compare_new_leading_bom_has_explicit_result_or_refuses_binary(self):
        a = self.source("reference", b"remove\n")
        for marker in (codecs.BOM_UTF8, codecs.BOM_UTF16_LE, codecs.BOM_UTF32_BE):
            raw = b"remove\n" + marker + b"inside\ninside\n"
            b = self.source("target", raw)
            if marker == codecs.BOM_UTF8:
                result = self.run_task("compare", [a], target=b)
                self.assertIn("encoding_note", result)
                self.assertEqual(Path(result["files"][0]).read_bytes(), codecs.BOM_UTF8 + raw[7:])
                self.assertEqual(Path(b).read_bytes(), raw)
                second = self.run_task("compare", [a], target=result["files"][0])
                self.assertEqual(second["output_lines"], 2)
            else:
                with self.assertRaisesRegex(ValueError, "BOM"):
                    self.run_task("compare", [a], target=b)
                self.assertEqual(Path(b).read_bytes(), raw)

    def test_merge_preserves_duplicates_boundaries_and_arbitrary_unmarked_bytes(self):
        paths = [self.source("a", b"same"), self.source("empty", b""),
                 self.source("b", codecs.BOM_UTF16_LE + "same\r\n密碼😀".encode("utf-16-le")),
                 self.source("c", b"\xff\nlast\r"), self.source("d", b"next\n\n")]
        with patch.object(engine, "_deduplicate", side_effect=AssertionError("must not dedup")):
            result = self.run_task("concatenate", paths)
        self.assertEqual(Path(result["files"][0]).read_bytes(),
                         b"same\nsame\r\n" + "密碼😀\n".encode() + b"\xff\nlast\r\r\nnext\n\n")
        self.assertEqual((result["input_lines"], result["output_lines"], result["removed_lines"]), (7, 7, 0))

    def test_strict_errors_all_modes_sources_and_target_untouched(self):
        invalid = [(codecs.BOM_UTF8, b"\xff"), (codecs.BOM_UTF16_LE, b"\x00\xd8"),
                   (codecs.BOM_UTF16_BE, b"\xdc\x00"), (codecs.BOM_UTF32_LE, b"\x00\x00\x11\x00"),
                   (codecs.BOM_UTF32_BE, b"\x00\x11\x00\x00")]
        a = self.source("reference", b"a\n")
        for bom, bad in invalid:
            source = self.source("bad", bom + bad)
            for mode in ("merge", "auto", "concatenate", "split", "compare"):
                previous = set((self.root / "out").glob("*"))
                with self.subTest(mode=mode, bom=bom):
                    if mode in ("merge", "auto"):
                        result = self.run_task(mode, [source])
                        self.assertEqual(result["skipped_lines"], 1)
                        self.assertTrue(all(Path(path).read_bytes() == b"" for path in result["files"]))
                    else:
                        with self.assertRaises((ValueError, RuntimeError)):
                            self.run_task(mode, [a] if mode == "compare" else [source],
                                          **({"target": source} if mode == "compare" else {}))
                        self.assertEqual(set((self.root / "out").glob("*")), previous)
                self.assertEqual(Path(source).read_bytes(), bom + bad)
                self.assertFalse(list(self.root.glob(".wordlist-*")))

    def test_unicode_split_bom_alignment_empty_and_reassembly(self):
        text = "\u0a00\u010a😀\r\n\n \n" + "😀" * 40000 + "\nlast\r"
        for bom, encoding, width in BOMS:
            for mode, value in (("parts", 3), ("size", 100)):
                raw = bom + text.encode(encoding)
                source = self.source("unicode", raw)
                result = self.run_task("split", [source], split_mode=mode, split_value=value)
                pieces = [Path(p).read_bytes() for p in result["files"]]
                payloads = [p[len(bom):] if width > 1 or i == 0 else p for i, p in enumerate(pieces)]
                self.assertEqual(bom + b"".join(payloads), raw)
                for i, data in enumerate(payloads):
                    data.decode(encoding, errors="strict")
                    if i < len(payloads) - 1:
                        self.assertTrue(data.endswith("\n".encode(encoding)))
                self.assertEqual(result["input_lines"], 5)
                if mode == "size":
                    for piece, payload in zip(pieces, payloads):
                        self.assertTrue(len(piece) <= value or payload.decode(encoding) == "😀" * 40000 + "\n")
            for data in (b"", bom):
                source = self.source("empty", data)
                result = self.run_task("split", [source])
                self.assertEqual([Path(p).read_bytes() for p in result["files"]], [bom] if data else [])

    def test_split_megabytes_buffered_and_size_source_single_pass(self):
        raw = (b"0123456789abcde\r\n" * 1048576) + b"last"
        source = self.source("large", raw)
        original_source = engine._source
        read_bytes = [0]
        @contextmanager
        def tracked_source(item):
            with original_source(item) as stream:
                class Reader:
                    def read(self, size=-1):
                        data = stream.read(size)
                        read_bytes[0] += len(data)
                        return data
                    def __getattr__(self, name):
                        return getattr(stream, name)
                yield Reader()
        for mode, value in (("parts", 7), ("size", 1024 * 1024)):
            read_bytes[0] = 0
            started = time.monotonic()
            with patch.object(engine, "_source", tracked_source):
                result = self.run_task("split", [source], split_mode=mode, split_value=value)
            elapsed = time.monotonic() - started
            pieces = [Path(p).read_bytes() for p in result["files"]]
            self.assertEqual(b"".join(pieces), raw)
            self.assertEqual(result["input_lines"], 1048577)
            self.assertEqual(read_bytes[0], len(raw) * (2 if mode == "parts" else 1))
            if mode == "size":
                self.assertTrue(all(len(p) <= value for p in pieces))
            else:
                lines = [p.count(b"\n") + int(not p.endswith(b"\n")) for p in pieces]
                self.assertLessEqual(max(lines) - min(lines), 1)
            print(f"SPLIT {mode} bytes={len(raw)} elapsed={elapsed:.3f}s pieces={len(pieces)}")
            self.assertLess(elapsed, 12)

    def test_unicode_cancel_and_empty_compare_save_as(self):
        a = self.source("a", "remove\n".encode())
        for bom, encoding, _ in BOMS:
            raw = bom + "remove\r\nkeep😀\nkeep😀".encode(encoding)
            b = self.source("b", raw)
            for phase in ("哈希分区", "保序写入", "完成"):
                event = Event()
                def cancel(payload):
                    if payload["phase"] == phase:
                        event.set()
                original = engine._Control.report
                def boundary(control, *args, **kwargs):
                    control.last = float("-inf")
                    return original(control, *args, **kwargs)
                with patch.object(engine._Control, "report", boundary), self.assertRaises(engine.WordlistCancelled):
                    engine.run_wordlist_operation(engine.WordlistRequest("compare", (a,), target=b,
                        output_dir=str(self.root / "out")), event, cancel)
                self.assertEqual(Path(b).read_bytes(), raw)
                self.assertFalse(list(self.root.rglob(".wordlist-*")))
                self.assertFalse(list(self.root.rglob("*.bak")))
            for empty in (b"", bom):
                Path(b).write_bytes(empty)
                result = self.run_task("compare", [a], target=b)
                self.assertEqual(Path(b).read_bytes(), empty)
                self.assertEqual(Path(result["files"][0]).read_bytes(), empty)


if __name__ == "__main__":
    unittest.main()
