"""发布副本的历史清理与新状态模型集成；仅使用临时夹具。"""

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import build_release
from modules.config_services import capture_settings_manager as manager_module
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.state_store import CrackStateStore


def _write(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, (dict, list)):
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        path.write_text(str(payload), encoding="utf-8")


class ReleaseCaptureStateTests(unittest.TestCase):
    """验证目录与 ZIP 同口径拒绝旧状态和用户分组。"""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = self.root / "config"
        self.capture = self.config / "capture"
        self.capture.mkdir(parents=True)
        _write(self.capture / "openwrt_settings.json", {
            "auth_method": "password", "private_key_path": "secret", "remember_password": True,
            "trusted_host_fingerprints": {"h": "x"}, "password": "secret", "scan_seconds": 60})
        _write(self.capture / "openwrt_state.json",
               {"verified_bssids": {"AA:BB:CC:DD:EE:FF": {"ssid": "private"}}})
        _write(self.capture / "openwrt_ui.json", {"access_point_column_widths": [48, 86]})
        _write(self.capture / "crack_settings.json", {
            "targets": [{"hash_file": "private"}], "groups": [{"name": "private"}],
            "root_order": ["private"], "compute_mode": "cpu", "gpu_device": "9",
            "dictionary_presets": [{"id": "private", "name": "private"}],
            "dictionaries": [{"path": "private"}],
            "wordlist_tools": {"min_length": 9, "max_length": 63},
            "dictionary_dir": "private", "import_dir": "private", "import_folder_dir": "private"})
        _write(self.capture / "crack_ui.json",
               {"settings_splitter_sizes": [40, 40], "info_splitter_sizes": [40, 40]})
        _write(self.config / "capture_settings.json", {"crack": {}, "openwrt": {}})
        _write(self.config / "capture_settings.crack-state.json", {"targets": []})
        _write(self.capture / "crack_state.recovery.json", "fixture-final-secret")
        _write(self.capture / "crack_state.json.fixture.tmp", "fixture-final-secret")
        with patch.object(build_release, "PACKAGE_DIR", self.root):
            build_release.clean_package_runtime_state()

    def _manager(self):
        env = patch.dict(os.environ, {"WINBOX_USER_CONFIG_DIR": str(self.root / "appdata")})
        env.start()
        self.addCleanup(env.stop)
        mirror = patch.object(manager_module, "CAPTURE_MIRROR_DIR", self.capture)
        mirror.start()
        self.addCleanup(mirror.stop)
        return CaptureSettingsManager()

    def _archive_config(self, name):
        with zipfile.ZipFile(self.root / name, "w") as archive:
            for path in sorted(self.config.rglob("*")):
                if path.is_file():
                    archive.write(path, str(path.relative_to(self.root)).replace("\\", "/"))
        return self.root / name

    def test_clean_release_loads_and_accepts_first_new_target(self):
        build_release.verify_capture_history(self.config)
        self.assertFalse((self.config / "capture_settings.json").exists())
        self.assertFalse((self.config / "capture_settings.crack-state.json").exists())
        manager = self._manager()
        store = CrackStateStore(manager)
        state = store.load_state()
        self.assertEqual(state, dict(version=2, grouping_version=2, targets=[], groups=[], root_order=[]))
        archive = self._archive_config("clean.zip")
        with zipfile.ZipFile(archive) as handle:
            build_release.verify_capture_history(zipfile.Path(handle, "config/"))
            for info in handle.infolist():
                if not info.is_dir():
                    content = handle.read(info)
                    self.assertNotIn(b"fixture-final-secret", content)
                    self.assertNotIn(b'"ssid": "private"', content)
        cleaned_settings = json.loads((self.capture / "openwrt_settings.json").read_text(encoding="utf-8"))
        self.assertEqual(cleaned_settings["trusted_host_fingerprints"], {})
        self.assertNotIn("password", cleaned_settings)
        settings = json.loads((self.capture / "crack_settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["compute_mode"], "gpu")
        self.assertEqual(settings["gpu_device"], "")
        self.assertEqual(settings["dictionary_presets"], [{"id": "default", "name": "默认", "dictionaries": []}])
        self.assertNotIn("targets", settings)
        ui = json.loads((self.capture / "crack_ui.json").read_text(encoding="utf-8"))
        self.assertNotIn("settings_splitter_sizes", ui)
        target = dict(target_id="new", group_id="", hash_file="new.22000")
        store.save([target], [], ["new"])
        self.assertEqual(store.load_state()["targets"], [target])

    def test_directory_and_zip_reject_stale_state(self):
        state_path = self.capture / "crack_state.json"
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
                archive = self._archive_config("fixture.zip")
                with zipfile.ZipFile(archive) as handle:
                    with self.assertRaises(build_release.BuildError):
                        build_release.verify_capture_history(zipfile.Path(handle, "config/"))
                _write(state_path, clean)

    def test_directory_and_zip_reject_recovery_snapshots_and_legacy_orphans(self):
        """备用快照、未提交文件与作废老文件同样不能随包发布。"""
        _write(self.capture / "crack_state.recovery.json", "fixture-final-secret")
        _write(self.config / "capture_settings.json", {"crack": {}})
        try:
            with self.assertRaises(build_release.BuildError):
                build_release.verify_capture_history(self.config)
            archive = self._archive_config("fixture.zip")
            with zipfile.ZipFile(archive) as handle:
                with self.assertRaises(build_release.BuildError):
                    build_release.verify_capture_history(zipfile.Path(handle, "config/"))
        finally:
            (self.capture / "crack_state.recovery.json").unlink()
            (self.config / "capture_settings.json").unlink()

    def test_settings_groups_cannot_leak_without_targets(self):
        settings = json.loads((self.capture / "crack_settings.json").read_text(encoding="utf-8"))
        settings["groups"] = [{"group_id": "old", "name": "private"}]
        (self.capture / "crack_settings.json").write_text(json.dumps(settings), encoding="utf-8")
        with self.assertRaises(build_release.BuildError):
            build_release.verify_capture_history(self.config)

    def test_default_preset_dictionary_references_are_preserved(self):
        defaults = [{"path": "{APP_DIR}\\bin\\dictionary.txt", "enabled": True},
                    {"path": "D:\\wordlists", "enabled": False, "excluded_paths": ["D:\\wordlists\\skip.txt"]}]
        settings = {"dictionary_presets": [
            {"id": "default", "name": "默认", "dictionaries": defaults},
            {"id": "other", "name": "Other", "dictionaries": [{"path": "private"}]}],
            "targets": [{"final_password": "private"}]}
        (self.capture / "crack_settings.json").write_text(json.dumps(settings), encoding="utf-8")
        with patch.object(build_release, "PACKAGE_DIR", self.root):
            build_release.clean_package_runtime_state()
        saved = json.loads((self.capture / "crack_settings.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["dictionary_presets"], [{"id": "default", "name": "默认", "dictionaries": defaults}])
        self.assertEqual(saved["dictionaries"], defaults)
        self.assertNotIn("targets", saved)
        build_release.verify_capture_history(self.config)


if __name__ == "__main__":
    unittest.main()
