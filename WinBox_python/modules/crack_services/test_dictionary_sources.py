"""字典准备安全回归；只生成临时合成数据，不执行 Hashcat。"""

import gzip
import io
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from threading import Event
from unittest.mock import patch

from .dictionary_sources import prepare_dictionaries, resolve_dictionary_sources, safe_member
from .output_protocol import HashcatOutputProtocol


class DictionarySourcesTests(unittest.TestCase):
    """核对来源顺序、缓存身份、有限资源和取消清理。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cache"
        self.cancel = Event()
        self.messages = []

    def prepare(self, sources):
        return prepare_dictionaries(sources, self.cache, self.cancel, self.messages.append)

    def zip(self, names):
        archive = self.root / "words.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as stream:
            for name, data in names:
                stream.writestr(name, data)
        return archive

    def test_folder_order_dedup_and_plain_text_never_read_or_copied(self):
        folder = self.root / "folder"
        folder.mkdir()
        for name in ("b.txt", "a.lst", "ignored.bin"):
            (folder / name).write_bytes(b"synthetic\n")
        with patch.object(Path, "open", side_effect=AssertionError("Plain dictionary must not be read")):
            result = self.prepare([folder, folder / "a.lst"])
        self.assertEqual(result, (str(folder / "a.lst"), str(folder / "b.txt")))
        self.assertFalse(self.cache.exists())

    def test_large_plain_file_uses_stat_only(self):
        source = self.root / "large.txt"
        source.write_bytes(b"fixture")
        original = Path.stat
        def sized(path, *args, **kwargs):
            value = original(path, *args, **kwargs)
            if path == source:
                from types import SimpleNamespace
                return SimpleNamespace(st_size=21 * 1024 ** 3, st_mtime_ns=value.st_mtime_ns, st_mode=value.st_mode)
            return value
        with patch.object(Path, "stat", sized), patch.object(Path, "open", side_effect=AssertionError("No full read")):
            self.assertEqual(self.prepare([source]), (str(source),))

    def test_zip_cache_is_reused_without_archive_read_and_identity_changes(self):
        archive = self.zip([("b.txt", b"two\n"), ("a.lst", b"one\n")])
        first = self.prepare([archive])
        stamps = [Path(path).stat().st_mtime_ns for path in first]
        with patch("zipfile.ZipFile", side_effect=AssertionError("Cache must not re-extract")):
            self.assertEqual(self.prepare([archive]), first)
        self.assertEqual([Path(path).stat().st_mtime_ns for path in first], stamps)
        self.zip([("b.txt", b"changed-content\n")])
        second = self.prepare([archive])
        self.assertNotEqual(Path(first[0]).parent, Path(second[0]).parent)
        self.assertTrue(all(Path(path).is_file() for path in first))

    def test_lazy_folder_plan_orders_members_deduplicates_and_finishes_with_mask(self):
        from .hashcat_runner import HashcatPlan
        folder = self.root / "folder"
        folder.mkdir()
        plain = folder / "a.txt"
        plain.write_bytes(b"fixture\n")
        archive = folder / "b.zip"
        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("z.txt", b"last\n")
            stream.writestr("a.lst", b"first\n")
        with patch("zipfile.ZipFile", side_effect=AssertionError("metadata enumeration must not open archives")):
            sources = resolve_dictionary_sources([folder, plain, archive], self.cancel)
        self.assertEqual(sources, (str(plain), str(archive)))
        plan = HashcatPlan(dictionaries=sources, dictionary_cache=self.cache, mask="?d")
        jobs = plan.iter_jobs(self.cancel, self.messages.append)
        self.assertEqual(next(jobs)[:3], ("dict", str(plain), 1))
        self.assertFalse(self.cache.exists())
        rest = list(jobs)
        self.assertEqual([Path(job[1]).name for job in rest], ["a.lst", "z.txt", "?d"])
        self.assertEqual([job[2] for job in rest], [2, 2, 3])
        self.assertEqual(rest[-1][0], "mask")

    def test_lazy_member_cancel_preserves_validated_cache_and_rejects_tampering(self):
        from .hashcat_runner import HashcatPlan
        archive = self.zip([("a.txt", b"first\n"), ("b.txt", b"second\n")])
        plan = HashcatPlan(dictionaries=(str(archive),), dictionary_cache=self.cache)
        jobs = plan.iter_jobs(self.cancel, self.messages.append)
        first = next(jobs)
        cached = list(self.cache.rglob("*.txt"))
        self.assertEqual(len(cached), 2)
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            next(jobs)
        self.assertTrue(all(path.is_file() for path in cached))
        self.assertFalse(list(self.cache.glob(".prepare-*")))
        self.cancel.clear()
        Path(first[1]).write_bytes(b"tampered-content\n")
        with self.assertRaises(ValueError):
            next(plan.iter_jobs(self.cancel, self.messages.append))
        self.assertTrue(all(path.is_file() for path in cached))

    def test_gzip_stream_and_cancel_cleanup(self):
        source = self.root / "words.txt.gz"
        with gzip.open(source, "wb") as stream:
            stream.write(bytes(range(256)) * 20000)
        result = self.prepare([source])
        self.assertEqual(Path(result[0]).stat().st_size, 256 * 20000)
        self.cache = self.root / "cancel-cache"
        def stop(payload):
            self.cancel.set()
        with self.assertRaises(InterruptedError):
            prepare_dictionaries([source], self.cache, self.cancel, stop)
        self.assertFalse(list(self.cache.glob("*")))
        self.assertTrue(source.is_file())

    def test_traversal_aliases_and_device_paths_rejected(self):
        for name in ("../escape.txt", "C:/escape.txt", "//server/word.txt", "words.txt:stream", "NUL.txt", "a./b.txt", "a/../b.txt", "a/./b.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_member(name)
        archive = self.zip([("../escape.txt", b"fixture")])
        with self.assertRaises(ValueError):
            self.prepare([archive])
        self.assertFalse((self.root / "escape.txt").exists())
        self.assertFalse(list(self.cache.glob("*")))

    def test_duplicates_symlinks_and_bombs_rejected(self):
        archive = self.zip([("A.txt", b"x"), ("a.txt", b"y")])
        with self.assertRaises(ValueError):
            self.prepare([archive])
        with zipfile.ZipFile(archive, "w") as stream:
            member = zipfile.ZipInfo("link.txt")
            member.create_system = 3
            member.external_attr = 0o120777 << 16
            stream.writestr(member, "../outside")
        with self.assertRaises(ValueError):
            self.prepare([archive])
        archive = self.zip([("huge.txt", b"x" * 1000000)])
        with patch("modules.crack_services.dictionary_sources.MAX_RATIO", 2), self.assertRaises(ValueError):
            self.prepare([archive])
        self.assertFalse(list(self.cache.glob("*")))

    def test_encrypted_zip_and_space_preflight(self):
        archive = self.zip([("words.txt", b"synthetic")])
        original = zipfile.ZipFile.infolist
        def encrypted(stream):
            items = original(stream)
            for item in items:
                item.flag_bits |= 1
            return items
        with patch.object(zipfile.ZipFile, "infolist", encrypted), self.assertRaises(ValueError):
            self.prepare([archive])
        with patch("shutil.disk_usage", return_value=type("Usage", (), {"free": 1})()), self.assertRaises(OSError):
            self.prepare([archive])

    def test_real_bundled_7zip_listing_extraction_and_cache(self):
        from modules.platform_services.windows_archive_tools import resolve_7zip_executable
        exe = resolve_7zip_executable()
        if not exe:
            self.skipTest("Bundled 7-Zip unavailable")
        folder = self.root / "input"
        folder.mkdir()
        (folder / "a.txt").write_bytes(b"synthetic-one\n")
        (folder / "b.lst").write_bytes(b"synthetic-two\n")
        (folder / "never-extract.exe").write_bytes(b"not executable; ignored fixture")
        archive = self.root / "fixture.7z"
        subprocess.run([str(exe), "a", str(archive), str(folder / "*")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=10)
        result = self.prepare([archive])
        self.assertEqual([Path(path).name for path in result], ["a.txt", "b.lst"])
        self.assertEqual(Path(result[0]).read_bytes(), b"synthetic-one\n")
        self.assertFalse(list(self.cache.rglob("*.exe")))
        with patch("modules.platform_services.process_capture.capture_process", side_effect=AssertionError("cache hit")):
            self.assertEqual(self.prepare([archive]), result)

    def test_no_newline_chunked_protocol_is_bounded_and_utf8_safe(self):
        phases, lines = [], []
        protocol = HashcatOutputProtocol(lines.append, lambda *event: phases.append(event))
        raw = "Dictionary cache building 字典.txt: 123 bytes (1.23%)Dictionary cache building 字典.txt: 456 bytes (4.56%)".encode()
        for byte in raw:
            protocol.feed(bytes([byte]))
        self.assertEqual([event[1] for event in phases], [123, 456])
        protocol.feed(b"X" * 65536)
        self.assertLessEqual(len(protocol.buffer), 16384)
        protocol.feed(b"\nStatus...........: Exhausted\n")
        protocol.finish()
        self.assertTrue(any("Status" in line for line in lines))

    def test_failure_diagnostic_bounds_redaction_and_unique_temp_files(self):
        from .crack_logging import FailureDiagnostic
        diagnostic = FailureDiagnostic()
        diagnostic.append("Candidates.#1....: never-log-password")
        diagnostic.append("Hash.Target......: never-log-hash")
        for index in range(2000):
            diagnostic.append(f"diagnostic-{index}: " + "x" * 1024)
        self.assertLessEqual(diagnostic.size, diagnostic.LIMIT)
        with patch("modules.crack_services.crack_logging.tempfile.gettempdir", return_value=str(self.root)):
            first = Path(diagnostic.save())
            second = Path(diagnostic.save())
        self.assertNotEqual(first, second)
        self.assertTrue(first.is_relative_to(self.root / "WinBox" / "diagnostics"))
        text = first.read_text(encoding="utf-8")
        self.assertIn("Earlier output omitted", text)
        self.assertIn("diagnostic-1999", text)
        self.assertNotIn("never-log", text)
        self.assertLess(first.stat().st_size, diagnostic.LIMIT + 256)


if __name__ == "__main__":
    unittest.main()
