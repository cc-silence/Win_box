"""双份存储仲裁回归：主/镜像的新旧、损坏、缺失与写入失败路径。

覆盖 ConfigPair 的读取仲裁契约（时间戳最新者胜、平局取主副本、
损坏按缺失处理）与写入契约（主副本失败抛出、镜像失败静默降级）。
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.config_services.config_store import ConfigPair


def _write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _meta(payload, ts):
    payload = dict(payload)
    payload["_winbox"] = {"last_write_ms": ts, "schema_version": 1}
    return payload


class IniPairTests(unittest.TestCase):
    """INI 双份：缺失、单边、平局与损坏仲裁。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="config-pair-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.pair = ConfigPair(self.root / "primary.ini", self.root / "mirror.ini")

    def test_both_missing_returns_none(self):
        self.assertIsNone(self.pair.read_newest_ini_text())

    def test_mirror_only_legacy_returns_mirror(self):
        (self.root / "mirror.ini").write_text("[ui]\ntheme = dark.qss\n", encoding="utf-8")
        text = self.pair.read_newest_ini_text()
        self.assertIn("theme = dark.qss", text)
        self.assertNotIn("winbox_meta", text)

    def test_primary_only_returns_primary(self):
        (self.root / "primary.ini").write_text("[ui]\ntheme = light.qss\n", encoding="utf-8")
        self.assertIn("theme = light.qss", self.pair.read_newest_ini_text())

    def test_tie_without_meta_prefers_primary(self):
        (self.root / "primary.ini").write_text("[ui]\ntheme = a\n", encoding="utf-8")
        (self.root / "mirror.ini").write_text("[ui]\ntheme = b\n", encoding="utf-8")
        self.assertIn("theme = a", self.pair.read_newest_ini_text())

    def test_unparsable_copy_falls_back_to_other(self):
        (self.root / "primary.ini").write_text("[ui\nbroken = \x00\n", encoding="utf-8")
        (self.root / "mirror.ini").write_text("[ui]\ntheme = b\n", encoding="utf-8")
        self.assertIn("theme = b", self.pair.read_newest_ini_text())

    def test_write_embeds_single_meta_section(self):
        self.pair.write_ini_text("[ui]\ntheme = dark.qss\n")
        for name in ("primary.ini", "mirror.ini"):
            text = (self.root / name).read_text(encoding="utf-8")
            self.assertEqual(text.count("[winbox_meta]"), 1)
        self.pair.write_ini_text("[ui]\ntheme = light.qss\n")
        for name in ("primary.ini", "mirror.ini"):
            text = (self.root / name).read_text(encoding="utf-8")
            self.assertEqual(text.count("[winbox_meta]"), 1)
        self.assertIn("theme = light.qss", self.pair.read_newest_ini_text())


class JsonPairTests(unittest.TestCase):
    """JSON 双份：新旧仲裁、损坏回退与写入失败路径。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="config-pair-json-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.pair = ConfigPair(self.root / "primary.json", self.root / "mirror.json")

    def test_newer_mirror_wins(self):
        _write_json(self.root / "primary.json", _meta({"v": 1}, 1000))
        _write_json(self.root / "mirror.json", _meta({"v": 2}, 2000))
        self.assertEqual(self.pair.read_newest_json(), {"v": 2})

    def test_newer_primary_wins(self):
        _write_json(self.root / "primary.json", _meta({"v": 3}, 3000))
        _write_json(self.root / "mirror.json", _meta({"v": 2}, 2000))
        self.assertEqual(self.pair.read_newest_json(), {"v": 3})

    def test_corrupt_primary_falls_back_to_mirror(self):
        (self.root / "primary.json").write_text("{broken", encoding="utf-8")
        _write_json(self.root / "mirror.json", _meta({"v": 2}, 2000))
        self.assertEqual(self.pair.read_newest_json(), {"v": 2})

    def test_meta_key_stripped_from_result(self):
        _write_json(self.root / "primary.json", _meta({"v": 1}, 1000))
        self.assertNotIn("_winbox", self.pair.read_newest_json())

    def test_mirror_write_failure_is_silent(self):
        real_write = ConfigPair._write_file

        def flaky(path, text):
            if Path(path) == self.root / "mirror.json":
                raise OSError("read-only")
            return real_write(path, text)

        with patch.object(ConfigPair, "_write_file", side_effect=flaky):
            self.pair.write_json({"v": 1})
        self.assertEqual(self.pair.read_newest_json(), {"v": 1})
        self.assertFalse((self.root / "mirror.json").exists())

    def test_primary_write_failure_raises(self):
        real_write = ConfigPair._write_file

        def flaky(path, text):
            if Path(path) == self.root / "primary.json":
                raise OSError("disk full")
            return real_write(path, text)

        with patch.object(ConfigPair, "_write_file", side_effect=flaky):
            with self.assertRaises(OSError):
                self.pair.write_json({"v": 1})


class StorageHintTests(unittest.TestCase):
    """storage_hint：拆分模式报双目录，老单文件模式报实际路径。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="storage-hint-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))

    def test_split_mode_reports_both_dirs(self):
        from modules.config_services import capture_settings_manager as manager_module
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        env = patch.dict(os.environ, {"WINBOX_USER_CONFIG_DIR": str(self.root / "appdata")})
        env.start()
        self.addCleanup(env.stop)
        mirror_patch = patch.object(manager_module, "CAPTURE_MIRROR_DIR", self.root / "mirror")
        mirror_patch.start()
        self.addCleanup(mirror_patch.stop)
        hint = CaptureSettingsManager().storage_hint()
        self.assertIn(str(self.root / "appdata" / "capture"), hint)
        self.assertIn(str(self.root / "mirror"), hint)

    def test_legacy_mode_reports_real_path(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        target = self.root / "manual.json"
        self.assertEqual(CaptureSettingsManager(target).storage_hint(), str(target))


if __name__ == "__main__":
    unittest.main()
