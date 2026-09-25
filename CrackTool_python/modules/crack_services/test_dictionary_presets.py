"""预设迁移、元数据冲突与真实队列完成记忆的定向验证。"""

from copy import deepcopy
from pathlib import Path
from threading import Event
from unittest.mock import patch
from .test_dictionary_import import DictionaryImportTests
from .test_crack_queue import CrackQueueFixture, FakeProcess
from .dictionary_import import prepare_preset_import
from .dictionary_sources import commit_dictionary_import
from modules.config_services.capture_settings_manager import CaptureSettingsManager


class PresetConfigurationTests(DictionaryImportTests):
    """继承临时文件夹具，同时回归原有导入契约。"""

    def test_legacy_migration_and_nested_unlimited_roundtrip(self):
        entries = [{"path": str(self.root / f"{i}.txt"), "enabled": i % 2 == 0,
                    "excluded_paths": [str(self.root / "excluded.txt")]} for i in range(65)]
        manager = CaptureSettingsManager(self.root / "settings.json")
        saved = manager.save({"crack": {"dictionaries": entries}})["crack"]
        self.assertEqual(saved["dictionary_presets"][0]["name"], "默认")
        self.assertEqual(saved["dictionary_presets"][0]["dictionaries"], saved["dictionaries"])
        saved["dictionary_presets"].append({"id": "second", "name": "独立", "dictionaries": entries})
        saved["selected_dictionary_presets"] = []
        saved["editing_dictionary_preset"] = "second"
        manager.save({"crack": saved})
        loaded = manager.load()["crack"]
        self.assertEqual(len(loaded["dictionary_presets"][1]["dictionaries"]), 65)
        self.assertEqual(loaded["selected_dictionary_presets"], [])
        self.assertEqual(loaded["editing_dictionary_preset"], "second")

    def test_cross_preset_same_path_allowed_and_size_only_matches_named(self):
        prior = self.file("prior.txt")
        new = self.file("new.txt")
        others = [{"path": str(prior), "enabled": False, "preset_name": "预设一"}]
        with patch.object(Path, "open", side_effect=AssertionError("content read")):
            plan = prepare_preset_import([], [prior, new], Event(), others, "预设二")
        self.assertEqual(len(plan["suspects"]), 2)
        self.assertEqual(plan["suspects"][0]["match_details"], [{"preset": "预设一", "path": str(prior)}])
        self.assertEqual({d["preset"] for d in plan["suspects"][1]["match_details"]}, {"预设一", "预设二"})
        self.assertEqual(len(commit_dictionary_import(plan, {str(prior), str(new)})), 2)
        self.assertEqual(commit_dictionary_import(plan, set()), [])


class PresetQueueTests(CrackQueueFixture):
    """假外部进程，真实服务、运行计划和完成标记。"""

    def presets(self):
        second = self.root / "second.txt"
        second.write_bytes(b"another-password")
        first = self.options["dictionaries"][0]
        self.options.update(dictionary_presets=[
            {"id": "one", "name": "一", "dictionaries": [first]},
            {"id": "two", "name": "二", "dictionaries": [first, {"path": str(second)}]}],
            selected_dictionary_presets=["one"], after_action="none")
        return second

    def test_switch_exhausted_target_keeps_attempt_and_completed_dictionary(self):
        second = self.presets()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        attempt = self.service.snapshot.targets[0].attempt
        self.options["selected_dictionary_presets"] = ["two"]
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([Path(args[-1]).name for args in self.args], ["dict.txt", second.name])
        self.assertEqual(self.service.snapshot.targets[0].attempt, attempt)
        self.service.reset_targets([self.service.snapshot.targets[0].target_id])
        self.assertEqual(self.service.snapshot.targets[0].attempt, attempt)
        self.assertEqual(set(self.service.snapshot.targets[0].completed_preset_ids), {"one", "two"})
        # 勾选预设全部已跑过时入口直接拒绝并弹窗，不再建 worker 空转。
        self.assertFalse(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2)
        self.service.clear_preset_history([self.service.snapshot.targets[0].target_id])
        self.assertEqual(self.service.snapshot.targets[0].attempt, attempt + 1)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 4)

    def test_none_refused_all_default_and_frozen_sources(self):
        second = self.presets()
        self.options["selected_dictionary_presets"] = []
        self.assertFalse(self.service.start_async(self.options))
        self.assertEqual(self.args, [])
        del self.options["selected_dictionary_presets"]
        self.assertTrue(self.service.start_async(self.options))
        self.options["dictionary_presets"][1]["dictionaries"].clear()
        self.finish()
        self.assertEqual([Path(args[-1]).name for args in self.args], ["dict.txt", second.name])

    def test_stop_restart_uses_new_selection(self):
        from PySide6.QtCore import QEventLoop, QTimer
        second = self.presets()
        self.factory = lambda: FakeProcess(hold=True)
        self.assertTrue(self.service.start_async(self.options))
        self.options["selected_dictionary_presets"] = ["two"]
        QTimer.singleShot(30, self.service.stop_async)
        self.finish()
        self.factory = lambda: FakeProcess()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(Path(self.args[-1][-1]), second)

    def test_folder_exclusions_union_and_disabled_sources(self):
        second = self.presets()
        self.options["dictionary_presets"] = [
            {"id": "one", "name": "一", "dictionaries": [{"path": str(self.root), "excluded_paths": [str(second)]}]},
            {"id": "two", "name": "二", "dictionaries": [{"path": str(second)}, {"path": str(self.root / "missing.txt"), "enabled": False}]}]
        self.options["selected_dictionary_presets"] = ["two", "one"]
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([Path(args[-1]).name for args in self.args], ["dict.txt", "second.txt"])
