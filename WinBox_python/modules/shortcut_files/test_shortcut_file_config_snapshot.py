"""常用文件管理器可选快照的轻量回归测试。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from modules.config_services.shortcut_files_manager import ShortcutFilesManager


class ShortcutFileConfigSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="shortcut-snapshot-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "shortcut_files.json"
        self.manager = ShortcutFilesManager(self.path)

    def config(self, item_id, group_id):
        return {
            "version": 1,
            "root_order": [group_id, item_id],
            "groups": [{"id": group_id, "name": f"Group {group_id}", "item_ids": [item_id]}],
            "items": [{"id": item_id, "name": f"Item {item_id}", "target_type": "file",
                       "target_path": "not-opened.txt", "icon_path": "", "notes": ""}],
        }

    def test_empty_snapshot_does_not_read_disk(self):
        with patch.object(self.manager, "load", side_effect=AssertionError("snapshot should avoid disk read")):
            for empty in ({}, self.manager.default_config()):
                self.assertEqual(self.manager.get_items(empty), {})
                self.assertEqual(self.manager.get_groups(empty), {})

    def test_default_calls_read_latest_disk_state(self):
        first = self.config("first", "first-group")
        self.manager.save(first)
        self.assertEqual(set(self.manager.get_items()), {"first"})
        self.assertEqual(set(self.manager.get_groups()), {"first-group"})

        second = self.config("second", "second-group")
        self.path.write_text(json.dumps(second), encoding="utf-8")
        self.assertEqual(set(self.manager.get_items()), {"second"})
        self.assertEqual(set(self.manager.get_groups()), {"second-group"})

    def test_snapshot_conversion_does_not_change_config_file(self):
        self.manager.save(self.config("item", "group"))
        before = self.path.read_bytes()
        snapshot = self.manager.load()
        self.manager.get_items(snapshot)
        self.manager.get_groups(snapshot)
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
