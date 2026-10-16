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



    def test_same_popup_theme_does_not_regenerate_scaled_stylesheet(self):
        from unittest.mock import patch
        from modules.ui_scale_manager import UiScaleManager
        combo=self.combo(CommonComboBox,True);combo.hidePopup()
        with patch.object(UiScaleManager,'scale_stylesheet',side_effect=AssertionError('duplicate scaling')):
            combo.set_light_theme(True)
            combo.changeEvent(QEvent(QEvent.StyleChange))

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
