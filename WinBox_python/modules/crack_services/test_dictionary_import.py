"""字典导入元数据与排除记录回归，只使用临时合成文件。"""

import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .dictionary_sources import (
    commit_dictionary_import, iter_dictionary_jobs, prepare_dictionary_import,
    resolve_dictionary_sources,
)
from .test_crack_queue import CrackQueueFixture


class DictionaryExclusionQueueTests(CrackQueueFixture):
    """真实服务队列冻结排除后的路径，外部执行沿用隔离夹具。"""

    def test_queue_excludes_rejected_folder_member_but_runs_same_size_files(self):
        folder = self.root / "folder"
        folder.mkdir()
        for name in ("a.txt", "b.txt", "c.txt"):
            (folder / name).write_bytes(b"same-size-input")
        self.options["dictionaries"] = [{"path": str(folder), "enabled": True,
                                        "excluded_paths": [str(folder / "b.txt")]}]
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2)
        self.assertEqual([Path(args[-1]).name for args in self.args], ["a.txt", "c.txt"])


class DictionaryImportTests(unittest.TestCase):
    """验证导入确认不替代运行完成记忆，且不读正文。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cancel = Event()

    def file(self, name, data=b"12345678"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_real_paths_order_and_size_only(self):
        prior = self.file("prior.txt")
        first = self.file("nested/" + "long_metadata_" * 12 + ".txt", b"abcdefgh")
        second = self.file("next.txt", b"87654321")
        clean = self.file("clean.txt", b"distinct size")
        with patch.object(Path, "open", side_effect=AssertionError("No content reads")), patch(
                "hashlib.sha256", side_effect=AssertionError("No content hashes")), patch(
                "hashlib.blake2b", side_effect=AssertionError("No content hashes")):
            plan = prepare_dictionary_import([{"path": str(prior), "enabled": False}],
                [first, second, first, clean], self.cancel, verify_content=False)
        self.assertEqual([item["path"] for item in plan["candidates"]],
                          list(map(str, [first, second, clean])))
        self.assertEqual(plan["suspects"][0]["matches"], (str(prior),))
        self.assertEqual(plan["suspects"][1]["matches"], (str(prior), str(first)))
        self.assertEqual([item["path"] for item in commit_dictionary_import(plan, set())],
                          [str(clean)])
        self.assertEqual(len(commit_dictionary_import(plan, {str(first), str(second)})), 3)

    def test_hash_confirms_identical_and_releases_different(self):
        prior = self.file("prior.txt", b"same-content-123")
        same = self.file("same.txt", b"same-content-123")
        different = self.file("different.txt", b"same-content-124")
        plan = prepare_dictionary_import([{"path": str(prior)}], [same, different], self.cancel)
        self.assertEqual([(item["path"], item["duplicate_of"]) for item in plan["confirmed"]],
                         [(str(same), str(prior))])
        self.assertEqual(plan["suspects"], [])
        self.assertEqual([item["path"] for item in commit_dictionary_import(plan, set())],
                         [str(different)])
        report = __import__("modules.crack_services.dictionary_sources",
                            fromlist=["duplicate_report"]).duplicate_report(plan, set())
        self.assertEqual([(item["path"], item["automatic"]) for item in report],
                         [(str(same), True)])

    def test_folder_exclusions_save_reopen_and_runtime_jobs(self):
        prior = self.file("prior.txt")
        skipped = self.file("folder/a.txt")
        accepted = self.file("folder/b.txt", b"87654321")
        clean = self.file("folder/c.txt", b"longer clean")
        folder = skipped.parent
        plan = prepare_dictionary_import([{"path": str(prior)}], [folder], self.cancel)
        sources = commit_dictionary_import(plan, {str(accepted)})
        self.assertEqual(sources[0]["path"], str(folder))
        self.assertEqual(sources[0]["excluded_paths"], [str(skipped)])
        manager = CaptureSettingsManager(self.root / "settings.json")
        manager.save({"crack": {"dictionaries": sources}})
        saved = manager.load()["crack"]["dictionaries"]
        with patch.object(Path, "open", side_effect=AssertionError("No runtime content comparison")):
            paths = resolve_dictionary_sources(saved, self.cancel)
            jobs = list(iter_dictionary_jobs(saved, self.root / "cache", self.cancel, lambda _: None))
        self.assertEqual(paths, (str(accepted), str(clean)))
        self.assertEqual([job[0] for job in jobs], list(paths))
        self.assertEqual(jobs[0][3][1], "")
        future = self.file("folder/d.txt", b"12345678")
        self.assertIn(str(future), resolve_dictionary_sources(saved, self.cancel))
        self.assertNotIn(str(skipped), resolve_dictionary_sources(saved, self.cancel))

    def test_opposite_case_names_import_without_content_reads(self):
        upper = self.file("8位大写字母组合.txt", b"ABCDEFGH")
        lower = self.file("8位小写字母组合.txt", b"abcdefgh")
        for existing, selected in (([], [upper, lower]), ([{"path": str(upper)}], [lower]),
                                   ([{"path": str(lower)}], [upper])):
            with self.subTest(selected=selected), patch.object(
                    Path, "open", side_effect=AssertionError("No content reads")):
                plan = prepare_dictionary_import(existing, selected, self.cancel)
            self.assertEqual(plan["suspects"], [])
            self.assertEqual([item["path"] for item in commit_dictionary_import(plan, set())],
                             [str(path) for path in selected])

    def test_opposite_case_only_filters_matching_pairs(self):
        upper = self.file("大写字母.txt")
        lower = self.file("小写字母.txt")
        unknown = self.file("普通字典.txt")
        plan = prepare_dictionary_import([{"path": str(upper)}, {"path": str(unknown)}],
                                         [lower], self.cancel)
        self.assertEqual(plan["suspects"], [])
        self.assertEqual([(item["path"], item["duplicate_of"]) for item in plan["confirmed"]],
                         [(str(lower), str(unknown))])
        for name in ("小写字母副本.txt", "大写小写混合.txt", "大小写混合.txt"):
            path = self.file(name)
            plan = prepare_dictionary_import([{"path": str(lower)}], [path], self.cancel)
            self.assertEqual(plan["suspects"], [])
            self.assertEqual([(item["path"], item["duplicate_of"]) for item in plan["confirmed"]],
                             [(str(path), str(lower))])
        plan = prepare_dictionary_import([{"path": str(lower)}], [lower], self.cancel)
        self.assertEqual(plan["candidates"], [])

    def test_folder_and_cross_preset_case_labels(self):
        from .dictionary_import import prepare_preset_import
        upper = self.file("大写字母.txt", b"ABCDEFGH")
        lower = self.file("folder/小写字母.txt", b"abcdefgh")
        plan = prepare_preset_import([], [lower.parent], self.cancel,
            others=[{"path": str(upper), "preset_name": "其他预设"}])
        self.assertEqual(plan["suspects"], [])
        sources = commit_dictionary_import(plan, set())
        self.assertEqual(resolve_dictionary_sources(sources, self.cancel), (str(lower),))
        unknown = self.file("unknown.txt", b"abcdefgh")
        plan = prepare_preset_import([], [lower], self.cancel,
            others=[{"path": str(upper), "preset_name": "大写组"},
                    {"path": str(unknown), "preset_name": "未知组"}])
        self.assertEqual(plan["suspects"], [])
        self.assertEqual([(item["path"], item["duplicate_of"]) for item in plan["confirmed"]],
                         [(str(lower), str(unknown))])

    def test_reimport_preserves_missing_exclusions_and_explicit_acceptance(self):
        prior = self.file("prior.txt")
        skipped = self.file("folder/a.txt")
        missing = skipped.parent / "not-present.txt"
        existing = [{"path": str(prior)}, {"path": str(skipped.parent), "enabled": False,
                    "excluded_paths": [str(skipped), str(missing)]}]
        plan = prepare_dictionary_import(existing, [skipped.parent], self.cancel)
        rejected = commit_dictionary_import(plan, set())[0]
        self.assertEqual(set(rejected["excluded_paths"]), {str(skipped), str(missing)})
        accepted = commit_dictionary_import(plan, {str(skipped)})[0]
        self.assertEqual(accepted["excluded_paths"], [str(missing)])
        self.assertEqual(existing[1]["excluded_paths"], [str(skipped), str(missing)])

    def test_more_than_4096_ordinary_sources_and_jobs_are_retained(self):
        folder = self.root / "many"
        for index in range(4100):
            self.file(f"many/{index:04}.txt")
        paths = resolve_dictionary_sources([folder], self.cancel)
        self.assertEqual(len(paths), 4100)
        sources = CaptureSettingsManager._crack_dictionaries([{"path": path} for path in paths])
        self.assertEqual(len(sources), 4100)
        self.assertEqual(len(list(iter_dictionary_jobs(paths, self.root / "cache", self.cancel, lambda _: None))), 4100)
        self.assertFalse((self.root / "cache").exists())

    def test_cancel_and_deadline_abort_preparation(self):
        source = self.file("input.txt")
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            prepare_dictionary_import([], [source], self.cancel)
        self.cancel.clear()
        with patch("modules.crack_services.dictionary_sources.time.monotonic", side_effect=[0, 121]):
            with self.assertRaises(TimeoutError):
                prepare_dictionary_import([], [source], self.cancel)
