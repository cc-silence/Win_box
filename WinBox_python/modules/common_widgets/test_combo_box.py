"""公共下拉框的实际几何、绘制及鼠标/键盘选择回归。"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QStyle, QStyleOptionViewItem

from modules import resources_rc  # noqa: F401
from modules.common_widgets.combo_box import CommonComboBox, ComboPopupDelegate
from modules.dialog_theme import checkbox_theme_stylesheet, combo_popup_stylesheet
from modules.main_pages.packet_capture.crack.dictionary_preset_widgets import DictionaryPresetCombo


class CommonComboTests(unittest.TestCase):
    """只构造小控件；不启动服务或读写用户配置。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            widget.hidePopup()
            widget.close()
            widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def combo(self, kind, light):
        combo = kind()
        self.widgets.append(combo)
        if isinstance(combo, DictionaryPresetCombo):
            combo.set_presets([{"id": "a", "name": "Alpha"}, {"id": "b", "name": "Beta"}], [])
        else:
            combo.addItems(["Alpha", "Beta", "Gamma"])
        combo.setStyleSheet(combo_popup_stylesheet(light))
        if isinstance(combo, CommonComboBox):
            combo.set_light_theme(light)
        combo.resize(200, 32)
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        return combo

    def indicator(self, combo, row):
        index = combo.model().index(row, 0)
        option = QStyleOptionViewItem()
        option.initFrom(combo.view())
        combo.view().itemDelegate().initStyleOption(option, index)
        option.rect = combo.view().visualRect(index)
        return combo.view().style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, option, combo.view())

    def test_popup_indicator_smaller_rows_roomier_and_check_image_visible(self):
        for light in (False, True):
            with self.subTest(light=light):
                old = self.combo(CommonComboBox, light)
                old.setItemData(0, 2, Qt.CheckStateRole)
                old.view().setProperty("winboxComboPopup", False)
                old.setStyleSheet(checkbox_theme_stylesheet(light))
                old.view().setStyleSheet(checkbox_theme_stylesheet(light))
                self.app.processEvents()
                previous = self.indicator(old, 0)
                previous_height = old.view().visualRect(old.model().index(0, 0)).height()
                old.hidePopup()
                combo = self.combo(DictionaryPresetCombo, light)
                rect = self.indicator(combo, 1)
                self.assertEqual(previous.width(), 16)
                self.assertEqual(rect.width(), 13)
                self.assertEqual(rect.height(), 13)
                self.assertGreaterEqual(combo.view().visualRect(combo.model().index(1, 0)).height(), previous_height + 4)
                QTest.mouseClick(combo.view().viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
                self.app.processEvents()
                self.assertEqual(combo.itemData(1, Qt.CheckStateRole), 2)
                image = combo.view().viewport().grab(rect).toImage()
                fill = "#8fc5ee" if light else "#4a8db7"
                self.assertTrue(any(image.pixelColor(x, y).name() == fill
                                    for x in range(image.width()) for y in range(image.height())))

    def test_multiselect_mouse_and_space_keep_popup_and_emit_once(self):
        combo = self.combo(DictionaryPresetCombo, False)
        emitted = []
        combo.selectionChanged.connect(emitted.append)
        QTest.mouseClick(combo.view().viewport(), Qt.LeftButton, Qt.NoModifier, self.indicator(combo, 1).center())
        self.assertEqual(emitted, [("a",)])
        self.assertEqual(combo.accessibleName(), "已选 1/2")
        self.assertTrue(combo.view().isVisible())
        combo.view().setCurrentIndex(combo.model().index(2, 0))
        QTest.keyClick(combo.view(), Qt.Key_Space)
        self.assertEqual(emitted, [("a",), ("a", "b")])
        self.assertEqual(combo.itemData(0, Qt.CheckStateRole), 2)
        self.assertTrue(combo.view().isVisible())

    def test_only_one_checkbox_changes_in_padded_popup(self):
        for light in (False, True):
            for direction in (Qt.LeftToRight, Qt.RightToLeft):
                with self.subTest(light=light, direction=direction):
                    combo = self.combo(DictionaryPresetCombo, light)
                    combo.setLayoutDirection(direction)
                    view = combo.view()
                    index = combo.model().index(1, 0)
                    images = []
                    for state in (0, 1, 2):
                        combo.setItemData(1, state, Qt.CheckStateRole)
                        option = QStyleOptionViewItem()
                        option.initFrom(view)
                        option.widget = view
                        view.itemDelegate().initStyleOption(option, index)
                        option.rect = view.visualRect(index)
                        option.direction = direction
                        indicator = view.style().subElementRect(
                            QStyle.SE_ItemViewItemCheckIndicator, option, view)
                        image = QImage(view.viewport().size(), QImage.Format_ARGB32)
                        image.fill(Qt.transparent)
                        painter = QPainter(image)
                        try:
                            view.itemDelegate().paint(painter, option, index)
                        finally:
                            painter.end()
                        images.append(image)
                    for image in images[1:]:
                        changes = [(x, y) for y in range(option.rect.top(), option.rect.bottom() + 1)
                                   for x in range(option.rect.left(), option.rect.right() + 1)
                                   if image.pixel(x, y) != images[0].pixel(x, y)]
                        self.assertTrue(changes)
                        self.assertTrue(all(indicator.contains(x, y) for x, y in changes),
                                        (indicator, min(x for x, _ in changes), max(x for x, _ in changes),
                                         min(y for _, y in changes), max(y for _, y in changes)))
    def test_single_choice_and_plain_qt_combo_share_popup_geometry(self):
        common = self.combo(CommonComboBox, True)
        common_height = common.view().visualRect(common.model().index(0, 0)).height()
        common.hidePopup()
        plain = self.combo(QComboBox, True)
        self.assertEqual(plain.view().visualRect(plain.model().index(0, 0)).height(), common_height)
        plain.hidePopup()
        common.showPopup()
        self.app.processEvents()
        QTest.mouseClick(common.view().viewport(), Qt.LeftButton, Qt.NoModifier,
                         common.view().visualRect(common.model().index(1, 0)).center())
        self.assertEqual(common.currentText(), "Beta")
        self.assertFalse(common.view().isVisible())
        self.assertIsInstance(common.view().itemDelegate(), ComboPopupDelegate)


if __name__ == "__main__":
    unittest.main()
