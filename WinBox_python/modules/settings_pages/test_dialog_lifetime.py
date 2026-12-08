"""临时设置弹窗读取结果后释放，可复用弹窗不受影响。"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QDialog, QWidget
from shiboken6 import isValid

from modules.settings_pages.dialog_lifetime import temporary_dialog
from modules.settings_pages import software_items_page as module
from modules.test_ui_scaling import test_application


class DialogLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def test_scope_keeps_result_alive_and_releases_on_exception(self):
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        dialog = QDialog(parent)
        with self.assertRaises(ValueError):
            with temporary_dialog(dialog):
                dialog.done(QDialog.Accepted)
                self.assertEqual(dialog.result(), QDialog.Accepted)
                self.assertTrue(isValid(dialog))
                raise ValueError("fixture")
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(isValid(dialog))
        self.assertEqual(parent.findChildren(QDialog), [])

    def test_software_tree_editor_confirm_cancel_and_repeated_open_release_controls(self):
        owner = SimpleNamespace(software_items_manager=object(), feature_policy=SimpleNamespace(host_mode=False))
        tree = module.SoftwareItemsTree(owner)
        self.addCleanup(tree.deleteLater)
        created = []

        class Editor(QDialog):
            Accepted = QDialog.Accepted

            def __init__(self, manager, item_data=None, parent=None, host_mode=False):
                super().__init__(parent)
                self.result_data = {"id": "fixture", "type": "software", "name": "fixture"}
                created.append(self)

            def exec(self):
                return self.Rejected if len(created) == 1 else self.Accepted

        with patch.object(module, "SoftwareItemDialog", Editor):
            tree.add_software()
            self.assertEqual(tree.topLevelItemCount(), 0)
            tree.add_software()
            self.assertEqual(tree.topLevelItemCount(), 1)
            for _ in range(4):
                tree.edit_current()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                self.assertEqual(tree.findChildren(QDialog), [])
        self.assertTrue(all(not isValid(dialog) for dialog in created))
        self.assertEqual(tree.export_items()[0]["name"], "fixture")


if __name__ == "__main__":
    unittest.main()
