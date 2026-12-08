"""常用文件刷新复用一次配置快照，分组预览只解析四个有效图标。"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.config_services.shortcut_files_manager import ShortcutFileItem, ShortcutFilesManager
from modules.settings_pages import shortcut_files_page as page


class ShortcutFilesGridEfficiencyTests(unittest.TestCase):
    def test_large_group_skips_invalid_ids_and_reads_one_snapshot_for_four_icons(self):
        with tempfile.TemporaryDirectory(prefix="settings-file-grid-") as directory:
            manager = ShortcutFilesManager(Path(directory) / "files.json")
            items = [ShortcutFileItem(f"Item {i}", "file", "unused.txt", item_id=f"item-{i}")
                     for i in range(1000)]
            members = ["missing-first", items[0].id, "missing-middle",
                       *(item.id for item in items[1:]), "missing-last"]
            config = {
                "version": 1, "root_order": ["group"],
                "groups": [{"id": "group", "name": "Group", "item_ids": members}],
                "items": [item.to_dict() for item in items],
            }
            window = SimpleNamespace(
                _shortcut_files_manager=manager, _shortcut_files_open_group_id="",
                _shortcut_files_grid=Mock(),
            )
            with patch.object(manager, "load", return_value=config) as load, \
                    patch.object(manager, "get_items", wraps=manager.get_items) as get_items, \
                    patch.object(manager, "get_groups", wraps=manager.get_groups) as get_groups, \
                    patch.object(page, "_item_icon", side_effect=lambda owner, item: item.id) as icon:
                page._refresh_grid(window)

            load.assert_called_once_with()
            get_items.assert_called_once_with(config)
            get_groups.assert_called_once_with(config)
            self.assertIs(get_items.call_args.args[0], config)
            self.assertIs(get_groups.call_args.args[0], config)
            self.assertEqual(icon.call_count, 4)
            nodes = window._shortcut_files_grid.set_nodes.call_args.args[0]
            self.assertEqual(len(nodes), 1)
            self.assertEqual(nodes[0]["preview_icons"], [item.id for item in items[:4]])
            self.assertEqual(nodes[0]["tooltip"], f"Group\n包含 {len(members)} 个项目")


if __name__ == "__main__":
    unittest.main()
