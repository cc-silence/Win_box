"""Isolated view sorting and theme-indicator regression tests."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from types import SimpleNamespace
from PySide6.QtCore import Qt, QCoreApplication, QEvent
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionHeader

from modules.crack_services.models import CrackTarget, TargetGroup
from ..capture_page_styles import CapturePageStyleManager
from ..openwrt.privacy_header_view import EYE_COLOR_DARK, EYE_COLOR_LIGHT
from .crack_target_table import CrackTargetTable
from .history_page import HistoryTargetTable


class TableSortingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widgets = []
        self.rows = tuple(CrackTarget(target_id=str(i), hash_file=f"synthetic-{i}",
            status=status) for i, status in enumerate(("pending", "running", "cracked", "exhausted")))

    def tearDown(self):
        for widget in self.widgets:
            widget.close()
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def table(self, history=False, busy=False):
        table = HistoryTargetTable() if history else CrackTargetTable()
        self.widgets.append(table)
        table.resize(900, 400)
        table.set_targets(self.rows, busy=busy)
        table.show()
        self.app.processEvents()
        return table

    def click(self, table, column=1):
        header = table.header()
        QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier,
                         header._section_rect(column).center())
        self.app.processEvents()

    @staticmethod
    def ids(table):
        return [table.topLevelItem(i).data(0, Qt.UserRole)
                for i in range(table.topLevelItemCount())]

    def test_work_page_sort_does_not_require_storage_callback(self):
        table = self.table()
        requests = []
        table.sortRequested.connect(lambda *args: requests.append(args))
        self.click(table)
        self.assertEqual(self.ids(table), ["2", "3", "0", "1"])
        self.click(table)
        self.assertEqual(self.ids(table), ["1", "0", "3", "2"])
        self.assertEqual(len(requests), 2)
        table.set_targets(self.rows)
        self.assertEqual(self.ids(table), ["1", "0", "3", "2"])

    def test_busy_sort_is_display_only_and_replay_keeps_order(self):
        table = self.table(busy=True)
        requests = []
        table.sortRequested.connect(lambda *args: requests.append(args))
        self.click(table)
        self.assertEqual(self.ids(table), ["2", "3", "0", "1"])
        table.set_targets(self.rows, busy=True)
        self.assertEqual(self.ids(table), ["2", "3", "0", "1"])
        self.assertEqual(requests, [])
        self.assertEqual([row.target_id for row in self.rows], ["0", "1", "2", "3"])

    def test_group_members_sort_without_moving_folders(self):
        from dataclasses import replace
        table = self.table()
        rows = tuple(replace(row, group_id="folder") for row in self.rows)
        table.set_targets(rows, groups=(TargetGroup("folder", "Synthetic"),),
                          root_order=("folder",))
        self.click(table)
        group = table.topLevelItem(0)
        self.assertEqual(group.data(0, Qt.UserRole), "folder")
        self.assertEqual([group.child(i).data(0, Qt.UserRole) for i in range(4)],
                         ["2", "3", "0", "1"])

    def test_both_tables_use_same_password_sort_and_missing_last(self):
        for history in (False, True):
            table = self.table(history)
            table.set_targets(self.rows, {"0": "z", "1": "a"})
            self.click(table, 4)
            self.assertEqual(self.ids(table)[:2], ["1", "0"])
            self.assertEqual(set(self.ids(table)[2:]), {"2", "3"})
            self.click(table, 4)
            self.assertEqual(self.ids(table)[:2], ["0", "1"])

    def test_arrow_has_explicit_theme_color_in_both_directions(self):
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for history in (False, True):
            table = self.table(history)
            for light in (False, True):
                table.setStyleSheet(styles._capture_stylesheet(light))
                table.set_light_theme(light)
                for _ in range(2):
                    self.click(table)
                    header = table.header()
                    option = QStyleOptionHeader()
                    header.initStyleOption(option)
                    header.initStyleOptionForIndex(option, 1)
                    option.rect = header._section_rect(1)
                    rect = header.style().subElementRect(QStyle.SE_HeaderArrow, option, header)
                    image = header.viewport().grab().toImage()
                    expected = QColor(EYE_COLOR_LIGHT if light else EYE_COLOR_DARK)
                    count = sum(image.pixelColor(x, y) == expected
                        for x in range(rect.left(), rect.right() + 1)
                        for y in range(rect.top(), rect.bottom() + 1))
                    self.assertGreater(count, 3, (history, light, header.sortIndicatorOrder(), rect))


if __name__ == "__main__":
    unittest.main()
