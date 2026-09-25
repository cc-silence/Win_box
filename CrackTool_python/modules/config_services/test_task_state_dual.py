"""独立任务配置的双份存储回归。

默认构造的管理器使用拆分模式（主副本走 CRACKTOOL_USER_CONFIG_DIR，镜像走
可 patch 的 TASK_MIRROR_DIR）；显式传路径仍是老单文件行为，由既有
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




class CrackStateDualTests(unittest.TestCase):
    """跑包账本主备双写、主坏读备。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="crack-state-dual-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root))
        self.env = patch.dict(os.environ, {"CRACKTOOL_USER_CONFIG_DIR": str(self.root / "appdata")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.mirror_patch = patch.object(manager_module, "CONFIG_DIR", self.root / "mirror")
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
