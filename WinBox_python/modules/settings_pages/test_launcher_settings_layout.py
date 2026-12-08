"""设置网格重排的控件复用、分组入口和数据失效回归。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QWidget, QVBoxLayout
from shiboken6 import isValid

from modules.config_services.quick_settings_manager import QuickSettingsItem
from modules.settings_pages import quick_settings_page as module
from modules.test_ui_scaling import test_application
from modules.ui_scale_manager import UiScaleManager


class LauncherSettingsLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def setUp(self):
        self.root = QWidget()
        UiScaleManager(100).publish(self.root)
        self.grid = module.QuickSettingsGridWidget(self.root)
        QVBoxLayout(self.root).addWidget(self.grid)
        self.root.resize(900, 700)
        self.root.show()
        self.addCleanup(self.dispose)

    def flush(self):
        self.app.processEvents()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def dispose(self):
        self.root.close()
        self.root.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def items(self):
        return [QuickSettingsItem(name="first", target_type="bat", target_path="fixture.bat"),
                QuickSettingsItem(name="group", target_type="separator", target_path="", entry_type="separator"),
                QuickSettingsItem(name="last", target_type="bat", target_path="fixture.bat"),
                QuickSettingsItem(name="empty", target_type="separator", target_path="", entry_type="separator")]

    def widgets(self):
        layout = self.grid._grid_layout
        return [layout.itemAt(index).widget() for index in range(layout.count())]

    def test_resize_reuses_cards_buttons_and_single_signal_connections(self):
        items = self.items()
        self.grid.set_items(items)
        self.flush()
        original = self.widgets()
        clicked = Mock()
        self.grid.item_double_clicked.connect(clicked)
        with patch.object(module, "_icon_pixmap_from_path", side_effect=AssertionError("icon reloaded")):
            for width in (640, 1200, 700, 920):
                self.root.resize(width, 700)
                self.flush()
                self.assertEqual(self.widgets(), original)
                for card in self.grid._card_layout._cards:
                    if card.item.is_separator:
                        self.assertEqual(card.width(), self.grid.width())
        self.grid._card_layout._cards[0].double_clicked.emit(items[0].id)
        clicked.assert_called_once_with(items[0].id)
        self.assertEqual(len(self.grid.findChildren(module.QuickSettingsGridItem)), len(items))

    def test_group_add_buttons_remain_correct_after_reflow_and_empty_reload(self):
        items = self.items()
        self.grid.set_items(items)
        self.flush()
        added = Mock()
        self.grid.add_requested.connect(added)
        for width in (700, 1000):
            self.root.resize(width, 700)
            self.flush()
        buttons = self.grid._card_layout._buttons
        for group_id in (None, items[1].id, items[3].id):
            QTest.mouseClick(buttons[group_id], Qt.LeftButton)
        self.assertEqual([call.args[0] for call in added.call_args_list],
                         [None, items[1].id, items[3].id])
        old_widgets = self.widgets()
        self.grid.set_items([])
        self.flush()
        self.assertTrue(all(not isValid(widget) for widget in old_widgets))
        self.assertEqual(self.grid._grid_layout.count(), 1)
        self.assertIsInstance(self.widgets()[0], QPushButton)
        self.assertEqual(self.grid.findChildren(module.QuickSettingsGridItem), [])

    def test_changed_data_replaces_cards_and_keeps_new_metadata(self):
        items = self.items()
        self.grid.set_items(items)
        self.flush()
        old = self.grid._card_layout._cards[0]
        items[0].name = "renamed"
        self.grid.set_items(items)
        self.flush()
        self.assertFalse(isValid(old))
        self.assertEqual(self.grid._card_layout._cards[0].name_label.text(), "renamed")


if __name__ == "__main__":
    unittest.main()
