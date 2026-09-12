"""公共高度、预设实际勾选绘制和主题几何的真实事件回归。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QStyle, QStyleOptionButton, QStyleOptionViewItem

from modules.common_widgets.resizable_list_panel import ResizableListPanel
from modules.common_widgets.icon_button import refresh_tool_button_icons
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.crack_service import CrackService
from modules.dialog_theme import checkbox_theme_stylesheet
from ..capture_page_styles import CapturePageStyleManager
from .crack_page import CrackPage


class SharedUiTests(unittest.TestCase):
    """只用临时配置和控件，不启动计算任务或电源操作。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = CaptureSettingsManager(Path(self.temp.name) / "settings.json")
        self.service = CrackService()
        self.service.configure_state(self.manager)
        self.page = CrackPage(self.service, self.manager.load()["crack"])
        self.page.settingsChanged.connect(self.save_page)
        self.styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        self.page.resize(1000, 760)
        self.page.show()
        self.app.processEvents()

    def save_page(self):
        self.manager.save({"crack": self.page.collect_settings()})

    def tearDown(self):
        self.page.dispose()
        self.page.close()
        self.page.deleteLater()
        self.service.shutdown()
        self.service.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        self.temp.cleanup()

    def panels(self):
        return ((self.page.dictionary_page, self.page.dictionary_page.dictionary_panel, None),
                (self.page.tools_page, self.page.tools_page.input_panel, "wordlist_tools"),
                (self.page.conversion_page, self.page.conversion_page.input_panel, "handshake_conversion"))

    def test_three_panels_real_drag_compact_geometry_and_hidden_persistence(self):
        # 显式高度继续沿用旧紧凑布局；转换页自动填充另有独立回归。
        self.page.conversion_page.input_panel.set_panel_height(240)
        self.page.conversion_page._save()
        for light in (False, True):
            self.page.setStyleSheet(self.styles._capture_stylesheet(light))
            for width in (760, 1000):
                self.page.resize(width, 760)
                for page, panel, key in self.panels():
                    self.page.tabs.setCurrentWidget(page)
                    self.app.processEvents()
                    self.assertIsInstance(panel, ResizableListPanel)
                    before = panel.panel_height
                    changed = []
                    connection = panel.heightChanged.connect(changed.append)
                    handle = panel.handle
                    self.assertTrue(handle.isVisible())
                    self.assertEqual(handle.cursor().shape(), Qt.SizeVerCursor)
                    start = handle.rect().center()
                    delta = {None: 30, "wordlist_tools": 40, "handshake_conversion": 50}[key]
                    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, start)
                    QTest.mouseMove(handle, start + QPoint(0, delta))
                    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, start)
                    self.app.processEvents()
                    self.assertEqual(panel.panel_height, before + delta)
                    self.assertEqual(changed, [before + delta])
                    panel.heightChanged.disconnect(connection)
                    self.assertEqual(panel.view.height(), panel.panel_height)
                    self.assertEqual(handle.y(), panel.view.geometry().bottom() + 1)
                    self.assertEqual(panel.layout().spacing(), 0)
                    content_layout = panel.parentWidget().layout().itemAt(2).layout()
                    self.assertEqual(content_layout.spacing(), 6)
                    self.assertEqual(content_layout.contentsMargins().top(), 0)
                    actions = content_layout.itemAt(content_layout.count() - 1).layout()
                    button = actions.itemAt(0).widget()
                    self.assertLessEqual(button.y() - panel.geometry().bottom() - 1, 6)
                    self.assertEqual(panel.height(), panel.view.height() + handle.height())
                    self.assertFalse(page.grab().isNull())
                    if key:
                        self.assertTrue(page.rect().contains(page.stop_button.mapTo(page, page.stop_button.rect().center())))
                    self.page.tabs.setCurrentWidget(self.page.work_page)
                    self.app.processEvents()
                    data = self.manager.load()["crack"]
                    saved = data[key]["input_table_height"] if key else data["dictionary_table_height"]
                    self.assertEqual(saved, before + delta)
                    self.assertEqual(panel.panel_height, saved)
                    hidden = page.collect_preferences() if key else page.collect_settings()
                    self.assertEqual(hidden["input_table_height" if key else "dictionary_table_height"], saved)
        rebuilt = CrackPage(self.service, self.manager.load()["crack"])
        try:
            self.assertEqual(rebuilt.dictionary_page.dictionary_panel.panel_height, 360)
            self.assertEqual(rebuilt.tools_page.input_panel.panel_height, 400)
            self.assertEqual(rebuilt.conversion_page.input_panel.panel_height, 440)
        finally:
            rebuilt.dispose()
            rebuilt.deleteLater()

    def test_height_normalization_and_no_execution_changes(self):
        for value, expected in ((None, 240), ("bad", 240), (-100, 240), (99999, 2000), (550, 550)):
            result = self.manager.normalize({"crack": {"dictionary_table_height": value,
                "wordlist_tools": {"input_table_height": value},
                "handshake_conversion": {"input_table_height": value}}})["crack"]
            self.assertEqual(result["dictionary_table_height"], expected)
            for key in ("wordlist_tools", "handshake_conversion"):
                self.assertEqual(result[key]["input_table_height"], None if key == "handshake_conversion" and value is None else expected)
        for service in (self.service.wordlist_tools, self.service.handshake_conversion):
            before = service.preferences
            service._shutting_down = True
            try:
                service.set_preferences(dict(before, input_table_height=440))
            finally:
                service._shutting_down = False
            self.assertEqual(service.preferences, dict(before, input_table_height=440))

    def test_cancel_height_drag_restores_without_saving(self):
        page, panel, _ = self.panels()[0]
        self.page.tabs.setCurrentWidget(page)
        self.app.processEvents()
        before = self.manager.load()
        changes = []
        panel.heightChanged.connect(changes.append)
        for kind in (QEvent.Hide, QEvent.UngrabMouse, QEvent.EnabledChange):
            start = panel.handle.rect().center()
            QTest.mousePress(panel.handle, Qt.LeftButton, Qt.NoModifier, start)
            QTest.mouseMove(panel.handle, start + QPoint(0, 50))
            self.assertEqual(panel.panel_height, 290)
            QApplication.sendEvent(panel.handle, QEvent(kind))
            QTest.mouseRelease(panel.handle, Qt.LeftButton, Qt.NoModifier, start)
            self.assertEqual(panel.panel_height, 240)
        self.assertEqual(changes, [])
        self.assertEqual(self.manager.load(), before)

    def test_plus_square_theme_icon_and_selected_color(self):
        page = self.page.dictionary_page
        self.page.tabs.setCurrentWidget(page)
        page.add_preset("second")
        tabs = page.preset_tabs
        icons = []
        for light, expected in ((False, "#22272e"), (True, "#d5dde9")):
            self.page.setStyleSheet(self.styles._capture_stylesheet(light))
            refresh_tool_button_icons(self.page, light)
            for width in (760, 1000):
                self.page.resize(width, 760)
                self.app.processEvents()
                self.assertEqual(tabs.plus.width(), tabs.plus.height())
                self.assertEqual(tabs.plus.height(), max(28, tabs.bar.sizeHint().height()))
                self.assertLessEqual(abs(tabs.plus.x() - tabs.bar.geometry().right() - 1), 4)
                image = tabs.bar.grab().toImage()
                rect = tabs.bar.tabRect(tabs.bar.currentIndex())
                point = QPoint(rect.center().x(), rect.top() + 5)
                ratio = image.devicePixelRatio()
                self.assertEqual(image.pixelColor(round(point.x() * ratio), round(point.y() * ratio)), QColor(expected))
            icon = tabs.plus.icon().pixmap(18, 18).toImage()
            self.assertFalse(icon.isNull())
            icons.append(icon.pixelColor(icon.width() // 2, icon.height() // 2))
        self.assertNotEqual(*icons)

    def test_popup_mouse_space_drawn_state_summary_and_single_save(self):
        tools = self.page.work_page.tools
        self.page.dictionary_page.add_preset("second")
        self.save_page()
        combo = tools.preset_combo
        selected_id = combo.itemData(2)
        changes = []
        combo.selectionChanged.connect(changes.append)
        for light in (False, True):
            self.page.setStyleSheet(self.styles._capture_stylesheet(light))
            combo.set_light_theme(light)
            combo.showPopup()
            self.app.processEvents()
            from modules.dialog_theme import combo_popup_stylesheet
            self.assertEqual(combo.view().styleSheet(), combo_popup_stylesheet(light))
            for row, expected in ((0, ()), (2, (selected_id,)), (2, ())):
                previous_count = len(changes)
                index = combo.model().index(row, 0)
                point = combo.view().visualRect(index).center()
                with patch.object(self.manager, "save", wraps=self.manager.save) as saved:
                    QTest.mouseClick(combo.view().viewport(), Qt.LeftButton, Qt.NoModifier, point)
                    self.assertEqual(saved.call_count, 1)
                self.assertEqual(len(changes), previous_count + 1)
                self.assertEqual(changes[-1], expected)
                self.assertTrue(combo.view().isVisible())
                self.assertEqual(combo._summary, f"已选 {len(expected)}/2")
                self.assertEqual(self.manager.load()["crack"]["selected_dictionary_presets"], list(expected))
                for i in (1, 2):
                    option = QStyleOptionViewItem()
                    combo.view().itemDelegate().initStyleOption(option, combo.model().index(i, 0))
                    self.assertEqual(option.checkState, Qt.Checked if combo.itemData(i) in expected else Qt.Unchecked)
                    self.assertIsInstance(combo.itemData(i, Qt.CheckStateRole), int)
            combo.view().setCurrentIndex(combo.model().index(2, 0))
            QTest.keyClick(combo.view(), Qt.Key_Space)
            self.assertEqual(changes[-1], (selected_id,))
            self.assertTrue(combo.view().isVisible())
            self.assertEqual(combo._summary, "已选 1/2")
            # 与公共 QCheckBox 比较实际 indicator 尺寸和选中图像。
            box = QCheckBox()
            box.setStyleSheet(checkbox_theme_stylesheet(light))
            box.setChecked(True)
            box.show()
            self.app.processEvents()
            option = QStyleOptionViewItem()
            index = combo.model().index(2, 0)
            combo.view().itemDelegate().initStyleOption(option, index)
            option.rect = combo.view().visualRect(index)
            rect = combo.view().style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, option, combo.view())
            check_option = QStyleOptionButton()
            box.initStyleOption(check_option)
            check_rect = box.style().subElementRect(QStyle.SE_CheckBoxIndicator, check_option, box)
            self.assertEqual(rect.width(), round(check_rect.width() * .8))
            self.assertEqual(rect.height(), round(check_rect.height() * .8))
            checked = combo.view().viewport().grab(rect).toImage()
            QTest.keyClick(combo.view(), Qt.Key_Space)
            unchecked = combo.view().viewport().grab(rect).toImage()
            self.assertNotEqual(checked, unchecked)
            box.close()
            box.deleteLater()
            # 下一主题从全选状态开始，再检查空选择不会被页面回放恢复。
            QTest.mouseClick(combo.view().viewport(), Qt.LeftButton, Qt.NoModifier,
                             combo.view().visualRect(combo.model().index(0, 0)).center())
            combo.hidePopup()


if __name__ == "__main__":
    unittest.main()
