"""禁止压缩字典的所有入口；不创建或删除用户解压缓存。"""

import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from .dictionary_availability import ProbeRequest, probe_sources
from .dictionary_import import prepare_preset_import
from .dictionary_sources import (CompressedDictionaryUnsupported, commit_dictionary_import,
                                 iter_dictionary_jobs, prepare_dictionary_import,
                                 prepare_dictionaries, resolve_dictionary_sources)


class TextDictionaryPolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cancel = Event()
        self.text = self.root / "ordinary.txt"
        self.text.write_bytes(b"password123\n")

    def test_explicit_archive_import_and_legacy_execution_rejected_without_extraction(self):
        for suffix in (".zip", ".7z", ".gz", ".ZIP", ".tar.gz"):
            path = self.root / ("input" + suffix)
            path.write_bytes(b"archive")
            with self.subTest(suffix=suffix), patch(
                    "modules.crack_services.dictionary_sources._extract",
                    side_effect=AssertionError("Automatic extraction must never run")):
                for operation in (
                    lambda: prepare_dictionary_import([], [path], self.cancel),
                    lambda: prepare_preset_import([], [path], self.cancel),
                    lambda: prepare_dictionaries([path], self.root / "cache", self.cancel, lambda _: None),
                    lambda: list(iter_dictionary_jobs([str(path)], self.root / "cache", self.cancel, lambda _: None)),
                ):
                    with self.assertRaisesRegex(CompressedDictionaryUnsupported, "自行解压"):
                        operation()
                self.assertFalse((self.root / "cache").exists())

    def test_recursive_folder_only_supplies_text_including_folder_named_like_archive(self):
        folder = self.root / "nested.zip"
        folder.mkdir()
        text = folder / "more.WORDLIST"
        text.write_bytes(b"another-password\n")
        for suffix in ("zip", "7z", "gz"):
            (folder / ("archive." + suffix)).write_bytes(b"unused")
        with patch("modules.crack_services.dictionary_sources._extract", side_effect=AssertionError):
            sources = resolve_dictionary_sources([self.root], self.cancel)
            self.assertEqual(set(sources), {str(self.text), str(text)})
            jobs = list(iter_dictionary_jobs(sources, self.root / "cache", self.cancel, lambda _: None))
            self.assertEqual({job[0] for job in jobs}, set(sources))
            plan = prepare_dictionary_import([], [folder], self.cancel)
            self.assertEqual([item["path"] for item in plan["candidates"]], [str(text)])
            self.assertEqual(commit_dictionary_import(plan, set())[0]["path"], str(folder))
        self.assertFalse((self.root / "cache").exists())

    def test_old_archive_preferences_do_not_block_new_text_import(self):
        old = {"path": str(self.root / "missing.zip"), "enabled": True}
        plan = prepare_preset_import([old], [self.text], self.cancel,
                                     others=[dict(old, preset_name="Old preset")])
        self.assertEqual([item["path"] for item in plan["candidates"]], [str(self.text)])
        self.assertEqual(old["enabled"], True)

    def test_preflight_reports_old_archive_and_continues_text_without_cache_changes(self):
        archive = self.root / "legacy.zip"
        archive.write_bytes(b"old")
        cache = self.root / "cache"
        cache.mkdir()
        retained = cache / "keep.txt"
        retained.write_bytes(b"existing cache is user data")
        report = probe_sources(ProbeRequest((str(archive), str(self.text))), self.cancel, lambda _: None)
        self.assertEqual(report["paths"], (str(self.text),))
        self.assertEqual(len(report["failures"]), 1)
        self.assertIn("不再支持压缩字典", next(iter(report["failures"].values())))
        failures = []
        jobs = list(iter_dictionary_jobs([str(archive), str(self.text)], cache, self.cancel,
                                        lambda _: None, failures.append))
        self.assertEqual([job[0] for job in jobs], [str(self.text)])
        self.assertEqual(len(failures), 1)
        self.assertEqual(list(cache.iterdir()), [retained])
        self.assertEqual(retained.read_bytes(), b"existing cache is user data")


if __name__ == "__main__":
    unittest.main()
