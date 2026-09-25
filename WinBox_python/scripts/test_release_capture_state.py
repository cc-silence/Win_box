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


    def _archive_config(self, name):
        with zipfile.ZipFile(self.root / name, "w") as archive:
            for path in sorted(self.config.rglob("*")):
                if path.is_file():
                    archive.write(path, str(path.relative_to(self.root)).replace("\\", "/"))
        return self.root / name



    def test_clean_release_keeps_router_only(self):
        build_release.verify_capture_history(self.config)
        self.assertEqual({p.name for p in self.capture.iterdir()},
                         {"openwrt_settings.json", "openwrt_state.json", "openwrt_ui.json"})
        router = json.loads((self.capture / "openwrt_settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("password", router)
        self.assertEqual(router["trusted_host_fingerprints"], {})
        with zipfile.ZipFile(self._archive_config("clean.zip")) as archive:
            build_release.verify_capture_history(zipfile.Path(archive, "config/"))
            self.assertFalse(any("crack" in n for n in archive.namelist()))

    def test_directory_and_zip_reject_any_removed_task_file(self):
        for name in ("crack_settings.json", "crack_state.json", "crack_ui.json"):
            with self.subTest(name=name):
                path = self.capture / name
                _write(path, {})
                with self.assertRaises(build_release.BuildError):
                    build_release.verify_capture_history(self.config)
                with zipfile.ZipFile(self._archive_config("dirty.zip")) as archive:
                    with self.assertRaises(build_release.BuildError):
                        build_release.verify_capture_history(zipfile.Path(archive, "config/"))
                path.unlink()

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




if __name__ == "__main__":
    unittest.main()
