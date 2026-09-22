"""抓包跑包配置拆分回归：6 文件各归其位、双存仲裁、单写隔离。

默认构造的管理器使用拆分模式（主副本走 WINBOX_USER_CONFIG_DIR，镜像走
可 patch 的 CAPTURE_MIRROR_DIR）；显式传路径仍是老单文件行为，由既有
测试覆盖，本文件只覆盖新模式。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.config_services import capture_settings_manager as manager_module
from modules.config_services.capture_settings_manager import CaptureSettingsManager


def _write(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class SplitModeTests(unittest.TestCase):
    """拆分模式下 6 文件落点、仲裁与隔离。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="capture-split-"))
        self.addCleanup(lambda: self._remove_tree(self.root))
        self.primary = self.root / "appdata"
        self.mirror = self.root / "mirror"
        self.env = patch.dict(os.environ, {"WINBOX_USER_CONFIG_DIR": str(self.primary)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.mirror_patch = patch.object(manager_module, "CAPTURE_MIRROR_DIR", self.mirror)
        self.mirror_patch.start()
        self.addCleanup(self.mirror_patch.stop)
        self.manager = CaptureSettingsManager()

    @staticmethod
    def _remove_tree(root):
        import shutil
        shutil.rmtree(root, ignore_errors=True)

    def _names(self, directory):
        directory = Path(directory)
        if not directory.is_dir():
            return set()
        return {path.name for path in directory.iterdir() if path.is_file()}

    def test_fresh_load_has_split_shape_without_legacy_keys(self):
        settings = self.manager.load()
        self.assertEqual(set(settings), {"crack", "openwrt"})
        self.assertNotIn("targets", settings["crack"])
        self.assertEqual(settings["openwrt"].get("verified_bssids"), {})
        self.assertNotIn("last_tab", settings["openwrt"])
        self.assertFalse(settings["openwrt"]["active_deauth"] is None)
        self.assertEqual(settings["crack"]["last_tab"], "work")

    def test_save_switch_writes_only_settings_files_dual(self):
        settings = self.manager.load()
        settings["openwrt"]["active_deauth"] = False
        self.manager.save(settings)
        primary = self.primary / "capture"
        mirror = self.mirror
        self.assertEqual(self._names(primary), {"openwrt_settings.json"})
        self.assertEqual(self._names(mirror), {"openwrt_settings.json"})
        content = json.loads((mirror / "openwrt_settings.json").read_text(encoding="utf-8"))
        self.assertIs(content["active_deauth"], False)
        self.assertNotIn("verified_bssids", content)
        self.assertNotIn("access_point_column_widths", content)

    def test_ui_file_is_mirror_only(self):
        settings = self.manager.load()
        settings["openwrt"]["access_point_column_widths"] = [48, 86, 150, 180, 88, 72, 80, 66]
        self.manager.save(settings)
        self.assertEqual(self._names(self.mirror), {"openwrt_ui.json"})
        self.assertFalse((self.primary / "capture").exists())

    def test_newer_mirror_wins_arbitration(self):
        _write(self.primary / "capture" / "openwrt_settings.json",
               {"active_deauth": False, "_winbox": {"last_write_ms": 1000, "schema_version": 1}})
        _write(self.mirror / "openwrt_settings.json",
               {"active_deauth": True, "_winbox": {"last_write_ms": 2000, "schema_version": 1}})
        settings = CaptureSettingsManager().load()
        self.assertIs(settings["openwrt"]["active_deauth"], True)

    def test_verified_state_is_isolated_dual_file(self):
        self.manager.save_openwrt_state({"AA:BB:CC:DD:EE:FF": {"ssid": "Home"}})
        self.assertEqual(self._names(self.primary / "capture"), {"openwrt_state.json"})
        self.assertEqual(self._names(self.mirror), {"openwrt_state.json"})
        state = self.manager.load_openwrt_state()
        self.assertEqual(state["AA:BB:CC:DD:EE:FF"]["ssid"], "Home")
        # 整包保存不带名单时不重写状态文件。
        before = (self.mirror / "openwrt_state.json").read_bytes()
        settings = self.manager.load()
        settings["openwrt"]["scan_seconds"] = 30
        self.manager.save(settings)
        self.assertEqual((self.mirror / "openwrt_state.json").read_bytes(), before)
        self.assertIn("openwrt_settings.json", self._names(self.mirror))

    def test_crack_targets_never_land_in_settings_files(self):
        settings = self.manager.load()
        settings["crack"]["targets"] = [{"hash_file": "x.22000"}]
        saved = self.manager.save(settings)
        self.assertNotIn("targets", saved["crack"])
        for directory in (self.primary / "capture", self.mirror):
            for name in self._names(directory):
                content = (directory / name).read_text(encoding="utf-8")
                self.assertNotIn("x.22000", content)

    def test_navigation_goes_to_ui_file_only(self):
        self.manager.save_crack_navigation("dictionary")
        self.assertEqual(self._names(self.mirror), {"crack_ui.json"})
        self.assertEqual(self.manager.load()["crack"]["last_tab"], "dictionary")

    def test_crack_state_paths_follow_split_dirs(self):
        primary, mirror = self.manager.crack_state_paths()
        self.assertEqual(primary.parent, self.primary / "capture")
        self.assertEqual(mirror.parent, self.mirror)
        self.assertTrue(str(primary).endswith("crack_state.json"))


class CrackStateDualTests(unittest.TestCase):
    """跑包账本主备双写、主坏读备。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="crack-state-dual-"))
        self.addCleanup(lambda: SplitModeTests._remove_tree(self.root))
        self.env = patch.dict(os.environ, {"WINBOX_USER_CONFIG_DIR": str(self.root / "appdata")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.mirror_patch = patch.object(manager_module, "CAPTURE_MIRROR_DIR", self.root / "mirror")
        self.mirror_patch.start()
        self.addCleanup(self.mirror_patch.stop)
        from modules.crack_services.state_store import CrackStateStore
        self.manager = CaptureSettingsManager()
        self.store = CrackStateStore(self.manager)

    def _record(self, target_id="t1"):
        return {"target_id": target_id, "hash_file": "x.22000", "source": "",
                "mode": "22000", "ssid": "", "ssid_hex": "", "bssid": "",
                "status": "pending", "note": "", "result_file": "", "selected": False,
                "attempt": 0, "found_dictionary": "", "processed": False,
                "group_id": "", "completed_preset_ids": []}

    def test_save_writes_primary_and_mirror(self):
        self.store.save([self._record()], [], None)
        self.assertTrue(self.store.path.is_file())
        primary, mirror = self.manager.crack_state_paths()
        self.assertEqual(self.store.path, primary)
        self.assertTrue(mirror.is_file())
        self.assertEqual(len(self.store.load()), 1)

    def test_load_falls_back_to_mirror_when_primary_lost(self):
        self.store.save([self._record()], [], None)
        self.store.path.unlink(missing_ok=True)
        self.store.recovery_path.unlink(missing_ok=True)
        records = self.store.load()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["target_id"], "t1")


if __name__ == "__main__":
    unittest.main()
