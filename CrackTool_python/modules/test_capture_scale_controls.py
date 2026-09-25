"""公共数字框、任务侧栏、实际列表行及标题图标的离屏回归。"""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import (
    QApplication,
    QWidget, QHBoxLayout, QVBoxLayout, QPushButton, QStyle, QStyleOptionSpinBox,
    QTableWidgetItem, QTreeWidgetItem, QStyleOptionViewItem, QSizePolicy,
)
from modules.ui_scale_manager import UiScaleManager
from modules.common_widgets.spin_box import CommonSpinBox, CommonDoubleSpinBox
from modules.common_widgets.action_scroll_area import ActionScrollArea
from modules.common_widgets.spaced_item_delegate import minimum_row_height
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.dialog_theme import spin_box_stylesheet, fallback_settings_stylesheet
from modules.main_pages.base_page_styles import light_base_page_stylesheet, dark_base_page_stylesheet
from modules.main_pages.packet_capture.capture_page_styles import CapturePageStyleManager
from modules.main_pages.packet_capture.crack.crack_tool_panel import CrackToolPanel
from modules.main_pages.packet_capture.crack.crack_target_table import CrackTargetTable
from modules.main_pages.packet_capture.crack.crack_settings_page import DictionaryTableWidget


class CaptureControlScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def apply(self, root, level, light):
        scale = UiScaleManager(level)
        scale.publish(root)
        scale.apply_application_font(self.app)
        scale.apply_bound_metrics(root)
        base = light_base_page_stylesheet("", scale) if light else dark_base_page_stylesheet(scale)
        style = CapturePageStyleManager(SimpleNamespace(scale_manager=scale))
        root.setStyleSheet(base + style._capture_stylesheet(light))
        return scale

    def test_numeric_editor_space_in_both_themes(self):
        root = QWidget()
        layout = QHBoxLayout(root)
        integer = CommonSpinBox(root)
        integer.setRange(0, 1048576)
        decimal = CommonDoubleSpinBox(root)
        decimal.setRange(0, 10000)
        decimal.setSuffix(" MB/s")
        for spin in (integer, decimal):
            spin.setObjectName("captureSpinBox")
            layout.addWidget(spin)
        root.show()
        for light in (True, False):
            for level in (100, 125, 150, 175, 100):
                self.apply(root, level, light)
                root.resize(1, 1)
                self.app.processEvents()
                for spin in (integer, decimal):
                    spin.setValue(spin.maximum())
                    option = QStyleOptionSpinBox()
                    spin.initStyleOption(option)
                    rect = spin.style().subControlRect(QStyle.CC_SpinBox, option, QStyle.SC_SpinBoxEditField, spin)
                    self.assertGreaterEqual(rect.width(), spin.fontMetrics().horizontalAdvance(spin.text()))
                    self.assertGreaterEqual(rect.height(), spin.fontMetrics().height())
        root.close()
        root.deleteLater()

    def test_compact_digits_keep_legacy_values_without_extra_space(self):
        root = QWidget()
        layout = QHBoxLayout(root)
        spin = CommonSpinBox(root)
        spin.setRange(0, 1048576)
        spin.set_compact_digits(2)
        spin.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(spin)
        root.show()
        for light in (True, False):
            for level in (100, 125, 150, 175, 100):
                self.apply(root, level, light)
                for value in (8, 64, 99, 1048576, 8):
                    spin.setValue(value)
                    self.app.processEvents()
                    option = QStyleOptionSpinBox()
                    spin.initStyleOption(option)
                    rect = spin.style().subControlRect(
                        QStyle.CC_SpinBox, option, QStyle.SC_SpinBoxEditField, spin)
                    needed = spin.fontMetrics().horizontalAdvance(spin.text())
                    self.assertGreaterEqual(rect.width(), needed)
                    if value <= 99:
                        two_digits = spin.fontMetrics().horizontalAdvance("88")
                        self.assertLessEqual(rect.width(), two_digits + UiScaleManager(level).px(12))
                    self.assertEqual(spin.value(), value)
        root.close()
        root.deleteLater()

    def test_shared_spin_button_theme_colors(self):
        from PySide6.QtGui import QColor
        root = QWidget()
        layout = QHBoxLayout(root)
        spin = CommonSpinBox(root)
        spin.setRange(0, 99)
        spin.setValue(64)
        layout.addWidget(spin)
        root.show()
        for light in (True, False):
            for level in (100, 125, 150, 175):
                scale = self.apply(root, level, light)
                spin.clearFocus()
                self.app.processEvents()
                option = QStyleOptionSpinBox()
                spin.initStyleOption(option)
                image = spin.grab().toImage()
                ratio = image.devicePixelRatio()
                expected = QColor("#eef6ff" if light else "#1e232a")
                for part in (QStyle.SC_SpinBoxUp, QStyle.SC_SpinBoxDown):
                    rect = spin.style().subControlRect(QStyle.CC_SpinBox, option, part, spin)
                    point = QPoint(rect.left() + scale.px(3), rect.center().y())
                    self.assertEqual(image.pixelColor(round(point.x() * ratio), round(point.y() * ratio)),
                                     expected, (light, level, part))
        root.close()
        root.deleteLater()

    def test_target_columns_scale_without_drift(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        tree = CrackTargetTable(root)
        layout.addWidget(tree)
        QTreeWidgetItem(tree, ["123", "Pending", "Signal", "AA:BB:CC:DD:EE:FF"])
        root.resize(1500, 400)
        root.show()
        for light in (True, False):
            for level in (100, 125, 150, 175, 100, 175, 100):
                scale = self.apply(root, level, light)
                tree.refresh_scale()
                self.app.processEvents()
                for column, base in ((0, 52), (2, 150), (4, 150)):
                    self.assertEqual(tree.columnWidth(column),
                                     max(scale.px(base), tree.header().sectionSizeHint(column)),
                                     (level, column))
                self.assertGreaterEqual(tree.columnWidth(1), tree._status_minimum_width)
                self.assertGreaterEqual(tree.columnWidth(0), tree.header().sectionSizeHint(0))
                self.assertEqual(tree.indentation(), scale.px(12))
            tree.setColumnWidth(2, 240)
            self.apply(root, 175, light)
            tree.refresh_scale()
            self.app.processEvents()
            self.assertEqual(tree.columnWidth(2), 420)
            self.apply(root, 100, light)
            tree.refresh_scale()
            self.assertEqual(tree.columnWidth(2), 240)
            tree.setColumnWidth(2, 150)
        root.close()
        root.deleteLater()


    def test_tool_panels_scroll_without_button_overlap(self):
        for panel_type in (CrackToolPanel,):
            root = QWidget()
            root.setObjectName("crackWorkPage")
            layout = QHBoxLayout(root)
            layout.addWidget(QWidget(root), 1)
            panel = panel_type({}, root)
            area = ActionScrollArea(panel, root)
            layout.addWidget(area)
            UiScaleManager().register_layout_tree(root)
            root.resize(1250, 400)
            root.show()
            for light in (True, False):
                for level in (100, 125, 150, 175, 100):
                    self.apply(root, level, light)
                    self.app.processEvents()
                    self.assertGreater(area.verticalScrollBar().maximum(), 0, (panel_type, level))
                    self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                    buttons = [b for b in panel.findChildren(QPushButton) if b.isVisible()]
                    rects = []
                    for button in buttons:
                        self.assertGreaterEqual(button.height(), button.fontMetrics().height() + 4)
                        rect = button.rect()
                        rect.moveTopLeft(button.mapTo(panel, QPoint(0, 0)))
                        for other in rects:
                            self.assertFalse(rect.intersects(other), (panel_type, level))
                        rects.append(rect)
                    area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
                    self.app.processEvents()
                    bottom = panel.open_dir_button
                    y = bottom.mapTo(area.viewport(), QPoint(0, bottom.height())).y()
                    self.assertLessEqual(y, area.viewport().height())
                    area.verticalScrollBar().setValue(0)
                    root.grab()
            root.close()
            root.deleteLater()

    def test_populated_list_rows_and_icons(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        targets = CrackTargetTable(root)
        dictionaries = DictionaryTableWidget(root, lambda paths: True)
        for n in range(12):
            QTreeWidgetItem(targets, [str(n), "待跑", "示例信号", "AA:BB:CC:DD:EE:FF"])
            dictionaries.add_source("C:/example/示例字典.txt", metadata={"folder": False, "size": 1048576})
        for view in (targets, dictionaries):
            layout.addWidget(view)
        root.resize(1300, 800)
        root.show()
        for light in (True, False):
            for level in (100, 125, 150, 175, 100):
                scale = self.apply(root, level, light)
                self.app.processEvents()
                for view in (targets, dictionaries):
                    rect = view.visualRect(view.model().index(0, 0))
                    self.assertGreaterEqual(rect.height(), minimum_row_height(view), (type(view), level))
                self.assertEqual(targets.iconSize().width(), scale.px(18))
                self.assertEqual(dictionaries.iconSize().width(), scale.px(18))
                root.grab()
        root.close()
        root.deleteLater()

    def test_dialog_close_icon_scales(self):
        root = QWidget()
        for light in (True, False):
            for level in (100, 125, 150, 175):
                scale = UiScaleManager(level)
                scale.publish(root)
                root.setStyleSheet(scale.scale_stylesheet(fallback_settings_stylesheet(light_theme=light)))
                dialog = FramelessDialog("测试", root)
                dialog.show()
                self.app.processEvents()
                self.assertEqual(dialog.close_btn.iconSize().width(), scale.px(20))
                self.assertFalse(dialog.close_btn.icon().isNull())
                dialog.grab()
                dialog.close()
                dialog.deleteLater()
        root.deleteLater()

    def test_real_wordlist_modes_keep_numeric_text(self):
        from modules.main_pages.packet_capture.crack.test_wordlist_tools_ui import WordlistToolsUiTests
        fixture = WordlistToolsUiTests()
        fixture.app = self.app
        fixture.setUp()
        try:
            root = fixture.page()
            tools = root.tools_page
            UiScaleManager().register_layout_tree(root)
            for light in (True, False):
                for level in (100, 125, 150, 175, 100):
                    self.apply(root, level, light)
                    for mode in ("auto", "compare", "filter", "auto"):
                        tools.operation.setCurrentIndex(tools.operation.findData(mode))
                        self.app.processEvents()
                        for spin in (tools.min_length, tools.max_length, tools.memory_mb):
                            option = QStyleOptionSpinBox()
                            spin.initStyleOption(option)
                            rect = spin.style().subControlRect(QStyle.CC_SpinBox, option, QStyle.SC_SpinBoxEditField, spin)
                            self.assertGreaterEqual(rect.width(), spin.fontMetrics().horizontalAdvance(spin.text()), (level, mode))
                        if os.environ.get("WINBOX_CONTROLS_SCREENSHOT") and light and level == 175 and mode == "compare":
                            root.grab().save(os.environ["WINBOX_CONTROLS_SCREENSHOT"])
        finally:
            fixture.tearDown()


if __name__ == "__main__":
    unittest.main()
