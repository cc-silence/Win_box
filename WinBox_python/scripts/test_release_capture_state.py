"""发布副本的历史清理与新状态模型集成；仅使用临时夹具。"""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import build_release
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.state_store import CrackStateStore


class ReleaseCaptureStateTests(unittest.TestCase):
    """验证目录与 ZIP 同口径拒绝旧状态和用户分组。"""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = self.root / "config"
        self.config.mkdir()
        self.manager = CaptureSettingsManager(self.config / "capture_settings.json")
        self.manager.path.write_text(json.dumps({
            "crack": {"targets": [{"hash_file": "private"}], "groups": [{"name": "private"}],
                      "root_order": ["private"], "compute_mode": "cpu", "gpu_device": "9",
                      "dictionary_presets": [{"id": "private", "name": "private"}],
                      "dictionaries": [{"path": "private"}],
                      "wordlist_tools": {"min_length": 9, "max_length": 63},
                      "settings_splitter_sizes": [40, 40], "info_splitter_sizes": [40, 40]},
            "openwrt": {"verified_bssids": [{"ssid": "private"}]}}), encoding="utf-8")
        CrackStateStore(self.manager).save([dict(target_id="private", group_id="", hash_file="private",
                                                 final_password="fixture-final-secret")])
        for suffix in ("recovery.json", "json.fixture.tmp", "recovery.json.fixture.tmp"):
            (self.config / ("capture_settings.crack-state." + suffix)).write_text(
                "fixture-final-secret", encoding="utf-8")
        with patch.object(build_release, "PACKAGE_DIR", self.root):
            build_release.clean_package_runtime_state()

    def test_clean_release_loads_and_accepts_first_new_target(self):
        build_release.verify_capture_history(self.config)
        store = CrackStateStore(self.manager)
        state = store.load_state()
        self.assertEqual(state, dict(version=2, grouping_version=2, targets=[], groups=[], root_order=[]))
        with zipfile.ZipFile(self.root / "clean.zip", "w") as archive:
            for path in self.config.iterdir():
                archive.write(path, "config/" + path.name)
        with zipfile.ZipFile(self.root / "clean.zip") as archive:
            build_release.verify_capture_history(zipfile.Path(archive, "config/"))
            for info in archive.infolist():
                if not info.is_dir():
                    self.assertNotIn(b"fixture-final-secret", archive.read(info))
        settings = self.manager.load()["crack"]
        self.assertEqual((settings["wordlist_tools"]["min_length"],
                          settings["wordlist_tools"]["max_length"]), (8, 64))
        self.assertEqual(settings["compute_mode"], "gpu")
        self.assertEqual(settings["gpu_device"], "")
        self.assertEqual(settings["dictionary_presets"], [{"id": "default", "name": "默认", "dictionaries": []}])
        self.assertEqual(settings["selected_dictionary_presets"], ["default"])
        self.assertEqual(settings["editing_dictionary_preset"], "default")
        self.assertEqual(settings["settings_splitter_sizes"], [825, 375])
        self.assertEqual(settings["info_splitter_sizes"], [500, 110])
        target = dict(target_id="new", group_id="", hash_file="new.22000")
        store.save([target], [], ["new"])
        self.assertEqual(store.load_state()["targets"], [target])

    def test_directory_and_zip_reject_old_missing_and_stale_state(self):
        state_path = CrackStateStore(self.manager).path
        clean = json.loads(state_path.read_text(encoding="utf-8"))
        for state in (dict(version=1, targets=[]), dict(version=2, targets=[]),
                      dict(clean, groups=[dict(group_id="old", name="private")]),
                      dict(clean, root_order=["old"]), None):
            with self.subTest(state=state):
                if state is None:
                    state_path.unlink()
                else:
                    state_path.write_text(json.dumps(state), encoding="utf-8")
                with self.assertRaises(build_release.BuildError):
                    build_release.verify_capture_history(self.config)
                with zipfile.ZipFile(self.root / "fixture.zip", "w") as archive:
                    for path in self.config.iterdir():
                        archive.write(path, "config/" + path.name)
                with zipfile.ZipFile(self.root / "fixture.zip") as archive:
                    with self.assertRaises(build_release.BuildError):
                        build_release.verify_capture_history(zipfile.Path(archive, "config/"))

    def test_directory_and_zip_reject_recovery_and_temporary_snapshots(self):
        """备用快照和未提交文件同样不能随包发布。"""
        for suffix in ("recovery.json", "json.fixture.tmp", "recovery.json.fixture.tmp"):
            with self.subTest(suffix=suffix):
                path = self.config / ("capture_settings.crack-state." + suffix)
                path.write_text("fixture-final-secret", encoding="utf-8")
                with self.assertRaises(build_release.BuildError):
                    build_release.verify_capture_history(self.config)
                with zipfile.ZipFile(self.root / "fixture.zip", "w") as archive:
                    for item in self.config.iterdir():
                        archive.write(item, "config/" + item.name)
                with zipfile.ZipFile(self.root / "fixture.zip") as archive:
                    with self.assertRaises(build_release.BuildError):
                        build_release.verify_capture_history(zipfile.Path(archive, "config/"))
                path.unlink()

    def test_legacy_settings_groups_cannot_leak_without_targets(self):
        settings = json.loads(self.manager.path.read_text(encoding="utf-8"))
        settings["crack"]["groups"] = [{"group_id": "old", "name": "private"}]
        self.manager.path.write_text(json.dumps(settings), encoding="utf-8")
        with self.assertRaises(build_release.BuildError):
            build_release.verify_capture_history(self.config)

    def test_default_preset_dictionary_references_are_preserved(self):
        defaults = [{"path": "{APP_DIR}\\bin\\dictionary.txt", "enabled": True},
                    {"path": "D:\\wordlists", "enabled": False, "excluded_paths": ["D:\\wordlists\\skip.txt"]}]
        settings = {"crack": {"dictionary_presets": [
            {"id": "default", "name": "默认", "dictionaries": defaults},
            {"id": "other", "name": "Other", "dictionaries": [{"path": "private"}]}],
            "targets": [{"final_password": "private"}]}}
        self.manager.path.write_text(json.dumps(settings), encoding="utf-8")
        with patch.object(build_release, "PACKAGE_DIR", self.root):
            build_release.clean_package_runtime_state()
        saved = json.loads(self.manager.path.read_text(encoding="utf-8"))["crack"]
        self.assertEqual(saved["dictionary_presets"], [{"id": "default", "name": "默认", "dictionaries": defaults}])
        self.assertEqual(saved["dictionaries"], defaults)
        self.assertEqual(saved["targets"], [])
        build_release.verify_capture_history(self.config)


if __name__ == "__main__":
    unittest.main()
