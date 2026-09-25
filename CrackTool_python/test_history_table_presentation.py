"""Task/history presentation differences without touching stored user records."""
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyleOptionViewItem
import test_independence as fixtures
from modules.crack_services.models import CrackTarget, TargetGroup
from modules.main_pages.packet_capture.crack import history_page


class HistoryPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.IndependenceTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.IndependenceTests()
        self.fixture.setUp()
        self.window = self.fixture.window
        self.tabs = self.window.page.crack_tab
        self.tabs.tabs.setCurrentIndex(self.tabs.TAB_KEYS.index("history"))
        self.table = self.tabs._pages["history"].table
        self.targets = (
            CrackTarget(target_id="one", ssid="synthetic-one", status="cracked",
                        group_id="folder", selected=True, found_dictionary="sample.txt"),
            CrackTarget(target_id="two", ssid="synthetic-two", status="exhausted", selected=True))
        self.table.set_targets(self.targets, groups=(TargetGroup("folder", "synthetic"),))
        self.fixture.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()
        self.fixture.doCleanups()

    def test_work_hides_hit_dictionary_history_preserves_it(self):
        work = self.tabs.work_page.targets
        self.assertTrue(work.isColumnHidden(5))
        self.assertFalse(self.table.isColumnHidden(5))
        self.assertTrue(self.table.isColumnHidden(6))
        self.assertEqual(self.table._items["one"].text(5), "sample.txt")

    def test_history_has_no_check_data_or_indicator_in_both_themes(self):
        for light in (True, False):
            self.window.light_theme = light
            for scale in (100, 125, 150, 175):
                self.window.set_appearance(scale, "default", "ask")
                self.fixture.app.processEvents()
                for identity, column in (("folder", 0), ("one", 1), ("two", 1)):
                    node = self.table._items[identity]
                    self.assertIsNone(node.data(column, Qt.CheckStateRole))
                    self.assertFalse(node.flags() & Qt.ItemIsUserCheckable)
                    option = QStyleOptionViewItem()
                    self.table.itemDelegate().initStyleOption(option, self.table.indexFromItem(node, column))
                    self.assertFalse(option.features & QStyleOptionViewItem.HasCheckIndicator)
                with patch.object(self.table.itemDelegate(), "_paint_locked_indicator") as paint:
                    self.table.viewport().grab()
                    paint.assert_not_called()
                self.assertFalse(self.table.isColumnHidden(5))
                self.assertTrue(self.tabs.work_page.targets.isColumnHidden(5))

    def test_history_space_cannot_check_but_rows_remain_deletable(self):
        node = self.table._items["two"]
        self.table.setCurrentItem(node, 1)
        QTest.keyClick(self.table, Qt.Key_Space)
        self.assertIsNone(node.data(1, Qt.CheckStateRole))
        calls = []
        self.table.groupDeleteRequested.connect(lambda groups, ids: calls.append((groups, ids)))
        real_menu = history_page.create_themed_menu
        def menu(parent, light):
            result = real_menu(parent, light)
            result.exec = lambda _point: result.actions()[0]
            return result
        with patch.object(history_page, "create_themed_menu", menu):
            self.table._open_menu(self.table.visualItemRect(node).center())
        self.assertEqual(calls, [((), ("two",))])

    def test_history_folder_arrow_still_expands_and_collapses(self):
        node = self.table._items["folder"]
        index = self.table.indexFromItem(node, 0)
        self.assertTrue(node.isExpanded())
        for expected in (False, True):
            point = self.table.group_arrow_rect(index).center()
            QTest.mouseClick(self.table.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.assertEqual(node.isExpanded(), expected)
            self.assertIsNone(node.data(0, Qt.CheckStateRole))
