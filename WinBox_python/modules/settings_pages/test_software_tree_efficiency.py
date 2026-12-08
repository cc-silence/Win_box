"""软件配置树只存自身字段，导出仍保留完整层级和业务配置。"""

import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from modules.settings_pages.software_items_page import SoftwareItemsTree, ITEM_DATA_ROLE
from modules.test_ui_scaling import test_application


class SoftwareTreeEfficiencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def setUp(self):
        self.tree = SoftwareItemsTree(SimpleNamespace())
        self.addCleanup(self.dispose)

    def dispose(self):
        self.tree.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_nested_tree_roundtrip_without_duplicate_children_metadata(self):
        items = [{"id": "root", "type": "folder", "name": "root", "notes": "kept",
                  "children": [{"id": "sub", "type": "folder", "name": "sub", "children": [
                      {"id": "app", "type": "software", "name": "fixture", "script": "fixture.py",
                       "enabled": False, "update": {"strategy": "download_only", "extra": [1, 2]}}
                  ]}]}]
        expected = copy.deepcopy(items)
        self.tree.load_items(items)
        folder = self.tree.topLevelItem(0)
        self.assertNotIn("children", folder.data(0, ITEM_DATA_ROLE))
        self.assertNotIn("children", folder.child(0).data(0, ITEM_DATA_ROLE))
        self.assertEqual(self.tree.export_items(), expected)
        folder.child(0).child(0).setText(0, "renamed")
        self.assertEqual(self.tree.export_items()[0]["children"][0]["children"][0]["name"], "renamed")
        self.assertEqual(items, expected)
        self.tree.load_items([])
        self.assertEqual(self.tree.export_items(), [])

    def test_batch_restores_original_update_state_after_build_failure(self):
        for enabled in (True, False):
            self.tree.setUpdatesEnabled(enabled)
            with patch.object(self.tree, "_item_from_node", side_effect=ValueError("fixture")):
                with self.assertRaises(ValueError):
                    self.tree.load_items([{}])
            self.assertEqual(self.tree.updatesEnabled(), enabled)


if __name__ == "__main__":
    unittest.main()
