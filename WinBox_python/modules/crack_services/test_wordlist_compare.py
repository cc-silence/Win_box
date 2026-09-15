"""比对事务验收：独立字节 oracle、强制分区与提交失败保护。"""

import io
import os
from pathlib import Path
import random
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from . import wordlist_operations as engine
from . import wordlist_compare as compare


class WordlistCompareTests(unittest.TestCase):
    """只使用本次临时目录，逐字节核对结果与未修改的来源。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.a = self.root / "a.txt"
        self.b = self.root / "b.txt"
        self.a.write_bytes(b"remove\r\n\n")
        self.raw = engine._UTF8_BOM + b"keep\r\nremove\nkeep\n\nlast\r"
        self.b.write_bytes(self.raw)
        self.output = self.root / "out"
        self.cancel = Event()

    def run_compare(self, callback=None, inputs=None):
        request = engine.WordlistRequest("compare", tuple(map(str, inputs or [self.a])),
                                        target=str(self.b), output_dir=str(self.output), memory_mb=16)
        if callback is not None:
            original = engine._Control.report
            def boundary(control, *args, **kwargs):
                control.last = float("-inf")
                return original(control, *args, **kwargs)
            with patch.object(engine._Control, "report", boundary):
                return engine.run_wordlist_operation(request, self.cancel, callback)
        return engine.run_wordlist_operation(request, self.cancel, callback)

    def assert_no_stage(self):
        self.assertEqual(list(self.root.rglob(".wordlist-*")), [])
        self.assertEqual(list(self.root.rglob("*.bak")), [])

    def test_preserve_bytes_order_repeated_unmatched_and_unique_output(self):
        reference = self.a.read_bytes()
        result = self.run_compare()
        expected = engine._UTF8_BOM + b"keep\r\nkeep\nlast\r"
        self.assertEqual(Path(result["files"][0]).read_bytes(), expected)
        self.assertEqual(self.b.read_bytes(), self.raw)
        self.assertEqual(Path(result["output_dir"]).parent, self.output)
        self.assertEqual(Path(result["files"][0]).name, "去重_b.txt")
        self.assertNotIn("backup", result)
        self.assertEqual((result["input_lines"], result["output_lines"], result["removed_lines"]), (5, 3, 2))
        second = self.run_compare()
        self.assertNotEqual(result["output_dir"], second["output_dir"])
        self.assertEqual(Path(result["files"][0]).read_bytes(), expected)
        self.assertEqual(self.a.read_bytes(), reference)
        self.assert_no_stage()

    def test_empty_bom_only_and_all_matching(self):
        for raw in (b"", engine._UTF8_BOM, b"remove\r\n\nremove", engine._UTF8_BOM + b"\n"):
            with self.subTest(raw=raw):
                self.b.write_bytes(raw)
                result = self.run_compare()
                self.assertEqual(Path(result["files"][0]).read_bytes(), engine._UTF8_BOM if raw.startswith(engine._UTF8_BOM) else b"")
                self.assertEqual(self.b.read_bytes(), raw)
                self.assert_no_stage()

    def test_random_oracle_forced_recursive_spill(self):
        rng = random.Random(9421)
        pool = [f"key-{i}".encode() for i in range(350)] + [b"", b" ", b"Case", b"case", b"\x00\xff", b"a\rb"]
        refs, known = [], set()
        for index in range(7):
            path = self.root / f"ref-{index}.txt"
            rows = [rng.choice(pool) for _ in range(90)]
            known.update(rows)
            path.write_bytes(b"".join(row + rng.choice([b"\n", b"\r\n"]) for row in rows))
            refs.append(path)
        originals = [p.read_bytes() for p in refs]
        lines = [rng.choice(pool + [b"unmatched"] * 50) + rng.choice([b"\n", b"\r\n"]) for _ in range(2000)]
        lines.append(b"last\r")
        raw = b"".join(lines)
        self.b.write_bytes(raw)
        def key(line):
            return line[:-2] if line.endswith(b"\r\n") else line[:-1] if line.endswith(b"\n") else line
        expected = b"".join(line for line in io.BytesIO(raw) if key(line) not in known)
        with patch.object(engine, "_MAX_RECORDS", 2), patch.object(engine, "_partition", wraps=engine._partition) as partition:
            result = self.run_compare(inputs=refs)
        self.assertGreater(partition.call_count, 1)
        self.assertEqual(Path(result["files"][0]).read_bytes(), expected)
        self.assertEqual(self.b.read_bytes(), raw)
        self.assertEqual([p.read_bytes() for p in refs], originals)
        self.assert_no_stage()

    def test_cancel_each_phase_preserves_target(self):
        prior = self.run_compare()
        saved = Path(prior["files"][0]).read_bytes()
        for phase in ("准备比对", "哈希分区", "精确比对", "保序写入", "完成"):
            self.cancel.clear()
            def callback(payload):
                if payload["phase"] == phase:
                    self.cancel.set()
            with self.subTest(phase=phase), self.assertRaises(engine.WordlistCancelled):
                self.run_compare(callback)
            self.assertEqual(self.b.read_bytes(), self.raw)
            self.assert_no_stage()
            self.assertEqual(list(self.output.iterdir()), [Path(prior["output_dir"])])
            self.assertEqual(Path(prior["files"][0]).read_bytes(), saved)

    def test_mutation_during_read_and_before_commit_preserved(self):
        for path in (self.a, self.b):
            for phase in ("哈希分区", "完成"):
                self.a.write_bytes(b"remove\n")
                self.b.write_bytes(self.raw)
                def callback(payload):
                    if payload["phase"] == phase:
                        path.write_bytes(b"external update\n")
                with self.subTest(path=path, phase=phase), self.assertRaisesRegex(ValueError, "变化"):
                    self.run_compare(callback)
                self.assertEqual(self.b.read_bytes(), b"external update\n" if path == self.b else self.raw)
                self.assert_no_stage()

    def test_output_write_sync_and_publish_failure(self):
        original_open = Path.open
        def fail_output(path, *args, **kwargs):
            if path.name == "去重_b.txt":
                raise PermissionError("synthetic output failure")
            return original_open(path, *args, **kwargs)
        prior = self.run_compare()
        for failure in (patch.object(Path, "open", fail_output),
                        patch.object(compare.os, "fsync", side_effect=OSError("synthetic full disk")),
                        patch.object(Path, "rename", side_effect=PermissionError("synthetic publish failure"))):
            with failure, self.assertRaises(OSError):
                self.run_compare()
            self.assertEqual(self.b.read_bytes(), self.raw)
            self.assert_no_stage()
            self.assertEqual(list(self.output.iterdir()), [Path(prior["output_dir"])])

    def test_target_hardlink_readonly_and_reference_alias_rejected(self):
        alias = self.root / "alias.txt"
        os.link(self.b, alias)
        self.run_compare()
        with self.assertRaisesRegex(ValueError, "硬链接"):
            self.run_compare(inputs=[alias])
        self.assertEqual(alias.read_bytes(), self.raw)
        self.assertEqual(self.b.read_bytes(), self.raw)
        self.assert_no_stage()

    def test_callback_failure_preserves_b(self):
        def callback(payload):
            if payload["phase"] == "完成":
                raise LookupError("synthetic subscriber failure")
        with self.assertRaises(LookupError):
            self.run_compare(callback)
        self.assertEqual(self.b.read_bytes(), self.raw)
        self.assert_no_stage()

    def test_same_size_replacement_identity_is_rechecked(self):
        def callback(payload):
            if payload["phase"] == "完成":
                replacement = self.root / "external.txt"
                replacement.write_bytes(self.raw)
                os.replace(replacement, self.b)
        with self.assertRaisesRegex(ValueError, "变化"):
            self.run_compare(callback)
        self.assertEqual(self.b.read_bytes(), self.raw)
        self.assert_no_stage()

    def test_required_output_and_existing_destination_preserved(self):
        for output in ("", " ", str(self.a)):
            request = engine.WordlistRequest("compare", (str(self.a),), output_dir=output, target=str(self.b))
            with self.assertRaises((ValueError, OSError)):
                engine.run_wordlist_operation(request, self.cancel, None)
        self.output.mkdir()
        destination = self.output / "wordlist-collision"
        destination.mkdir()
        sentinel = destination / "去重_b.txt"
        sentinel.write_bytes(b"prior output")
        collision = patch.object(engine.uuid, "uuid4", return_value=type("Id", (), {"hex": "collision"})())
        def collide(payload):
            if payload["phase"] == "完成":
                collision.start()
        try:
            with self.assertRaisesRegex(FileExistsError, "结果目录已存在"):
                self.run_compare(collide)
        finally:
            collision.stop()
        self.assertEqual(sentinel.read_bytes(), b"prior output")
        self.assertEqual(self.b.read_bytes(), self.raw)
        self.assert_no_stage()

    def test_existing_user_backup_is_untouched(self):
        existing = self.root / "b.txt.user.bak"
        existing.write_bytes(b"user backup")
        self.run_compare()
        self.assertEqual(existing.read_bytes(), b"user backup")
        self.assertEqual(list(self.root.rglob("*.bak")), [existing])

    def run_multi(self, refs, targets, **options):
        request = engine.WordlistRequest("compare", tuple(map(str, refs)),
                                         output_dir=str(self.output), memory_mb=16,
                                         targets=tuple(map(str, targets)), **options)
        return engine.run_wordlist_operation(request, self.cancel, None)

    def test_multi_target_each_filtered_and_named(self):
        ref = self.root / "ref.txt"
        ref.write_bytes(b"shared\n")
        first = self.root / "one.txt"
        first.write_bytes(b"shared\nkeep-one\n")
        second = self.root / "two.txt"
        second.write_bytes(b"shared\nkeep-two\nkeep-two\n")
        result = self.run_multi([ref], [first, second])
        outputs = {Path(path).name: Path(path).read_bytes() for path in result["files"]}
        self.assertEqual(outputs["去重_one.txt"], b"keep-one\n")
        # 未勾选内部去重时，目标文件内部重复保留。
        self.assertEqual(outputs["去重_two.txt"], b"keep-two\nkeep-two\n")
        self.assertEqual((result["input_lines"], result["output_lines"], result["removed_lines"]), (5, 3, 2))
        self.assertEqual(first.read_bytes(), b"shared\nkeep-one\n")
        self.assertEqual(second.read_bytes(), b"shared\nkeep-two\nkeep-two\n")
        self.assert_no_stage()

    def test_multi_target_inner_dedup_prefers_larger_file(self):
        ref = self.root / "ref.txt"
        ref.write_bytes(b"shared\n")
        big = self.root / "big.txt"
        big.write_bytes(b"dup\nbig-only\n")
        small = self.root / "small.txt"
        small.write_bytes(b"dup\n")
        result = self.run_multi([ref], [small, big], compare_inner_dedup=True)
        outputs = {Path(path).name: Path(path).read_bytes() for path in result["files"]}
        self.assertEqual(outputs["去重_big.txt"], b"dup\nbig-only\n")
        self.assertEqual(outputs["去重_small.txt"], b"")
        self.assert_no_stage()

    def test_file_level_duplicates_on_both_sides(self):
        ref = self.root / "ref.txt"
        ref.write_bytes(b"shared\n")
        ref_copy = self.root / "ref-copy.txt"
        ref_copy.write_bytes(b"shared\n")
        target = self.root / "t.txt"
        target.write_bytes(b"shared\nkeep\n")
        target_copy = self.root / "t-copy.txt"
        target_copy.write_bytes(b"shared\nkeep\n")
        result = self.run_multi([ref, ref_copy], [target, target_copy])
        outputs = {Path(path).name: Path(path).read_bytes() for path in result["files"]}
        self.assertEqual(outputs["去重_t.txt"], b"keep\n")
        # 目标侧重复文件不参与对比，保留空输出占位。
        self.assertEqual(outputs["去重_t-copy.txt"], b"")
        self.assertEqual(result["duplicate_files"], 2)
        self.assert_no_stage()


if __name__ == "__main__":
    unittest.main()
