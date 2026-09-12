"""真实 popup 输入、保存回放与主题几何回归，不调用内部切换函数。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.crack_service import CrackService
from modules.dialog_theme import combo_popup_stylesheet
from modules.main_pages.packet_capture_page import PacketCapturePage
from .crack_page import CrackPage
from .dictionary_preset_widgets import DictionaryPresetCombo
from ..capture_page_styles import CapturePageStyleManager


class PresetPopupEventTests(unittest.TestCase):
    """使用完整页面和实际保存入口，只写临时配置。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = CaptureSettingsManager(Path(self.temp.name) / "settings.json")
        self.settings = self.manager.load()
        self.settings["crack"].update(dictionary_presets=[
            {"id": "default", "name": "First", "dictionaries": []},
            {"id": "two", "name": "Second", "dictionaries": []}],
            selected_dictionary_presets=["default", "two"])
        self.service = CrackService()
        self.page = CrackPage(self.service, self.settings["crack"])
        self.saves = []
        def save():
            self.manager.save(self.settings)
            self.saves.append(self.manager.load()["crack"]["selected_dictionary_presets"])
        self.host = SimpleNamespace(settings=self.settings, crack_tab=self.page,
                                    crack_service=self.service, _save_settings_with_feedback=save)
        self.page.settingsChanged.connect(lambda: PacketCapturePage._save_crack_settings(self.host))
        self.page.resize(1000, 750)
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page.dispose()
        self.page.close()
        self.page.deleteLater()
        self.service.shutdown()
        self.service.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.temp.cleanup()

    def test_popup_mouse_space_save_reopen_and_model_stability(self):
        combo = self.page.work_page.tools.preset_combo
        emitted, resets = [], []
        combo.selectionChanged.connect(emitted.append)
        combo.model().modelReset.connect(lambda: resets.append(True))
        self.page.scale_manager = None
        for name in ("info_panel", "settings_info_panel", "signal_info_panel", "crack_info_panel",
                     "crack_settings_info_panel", "wordlist_info_panel", "conversion_info_panel"):
            setattr(self.page, name, SimpleNamespace(refresh_font=lambda: None))
        styles = CapturePageStyleManager(self.page)
        for light in (False, True):
            self.page.light_theme = light
            styles._apply_styles()
            QTest.mouseClick(combo, Qt.LeftButton)
            self.app.processEvents()
            self.assertTrue(combo.view().isVisible())
            self.assertIsNot(combo.view().window(), combo.window())
            for row, keyboard, expected, all_state in (
                    (1, False, ["two"], 1), (1, True, ["default", "two"], 2),
                    (0, False, [], 0), (0, True, ["default", "two"], 2)):
                index = combo.model().index(row, 0)
                if keyboard:
                    combo.view().setCurrentIndex(index)
                    QTest.keyClick(combo.view(), Qt.Key_Space)
                else:
                    option = QStyleOptionViewItem()
                    option.initFrom(combo.view())
                    combo.view().itemDelegate().initStyleOption(option, index)
                    option.rect = combo.view().visualRect(index)
                    indicator = combo.view().style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, option, combo.view())
                    QTest.mouseClick(combo.view().viewport(), Qt.LeftButton, Qt.NoModifier, indicator.center())
                self.app.processEvents()
                self.assertTrue(combo.view().isVisible())
                self.assertEqual(emitted[-1], tuple(expected))
                self.assertEqual(self.saves[-1], expected)
                self.assertEqual(combo.accessibleName(), f"已选 {len(expected)}/2")
                self.assertEqual(combo.itemData(0, Qt.CheckStateRole), all_state)
                for item_row, identity in ((1, "default"), (2, "two")):
                    self.assertEqual(combo.itemData(item_row, Qt.CheckStateRole), 2 if identity in expected else 0)
                self.assertEqual(combo.view().styleSheet(), combo_popup_stylesheet(light))
                checked = combo.view().visualRect(combo.model().index(2, 0))
                image = combo.view().viewport().grab(checked).toImage()
                fill = "#8fc5ee" if light else "#4a8db7"
                has_fill = any(image.pixelColor(x, y).name() == fill
                               for x in range(min(image.width(), 24)) for y in range(image.height()))
                self.assertEqual(has_fill, "two" in expected, (light, combo.view().metaObject().className(),
                    combo.view().style().metaObject().className(), Counter(
                    image.pixelColor(x, y).name() for x in range(min(image.width(), 32))
                    for y in range(image.height())).most_common(12)))
            combo.hidePopup()
            self.page.work_page.tools.load_settings(self.manager.load()["crack"])
        self.assertEqual(len(emitted), 8)
        self.assertEqual(len(self.saves), 8)
        self.assertEqual(resets, [])

    def test_loaded_selection_counts_only_existing_unique_ids(self):
        combo = DictionaryPresetCombo(self.page)
        combo.set_presets([{"id": "one", "name": "First"}], ["one", "one", "removed"])
        self.assertEqual(combo.accessibleName(), "已选 1/1")
        self.assertEqual(combo.itemData(0, Qt.CheckStateRole), 2)
        combo.set_presets([], [])
        self.assertEqual(combo.accessibleName(), "已选 0/0")
        self.assertEqual(combo.itemData(0, Qt.CheckStateRole), 0)

    def test_full_page_square_plus_selected_colors_and_overflow(self):
        self.page.tabs.setCurrentWidget(self.page.dictionary_page)
        tabs = self.page.dictionary_page.preset_tabs
        for light, color in ((False, "#22272e"), (True, "#d5dde9")):
            self.page.setStyleSheet(CapturePageStyleManager(SimpleNamespace(scale_manager=None))._capture_stylesheet(light))
            self.app.processEvents()
            self.assertEqual(tabs.plus.width(), tabs.plus.height())
            self.assertEqual(tabs.plus.height(), tabs.bar.tabRect(0).height())
            self.assertLessEqual(tabs.plus.height(), 40)
            self.assertFalse(tabs.plus.icon().isNull())
            image = tabs.bar.grab().toImage()
            self.assertTrue(any(image.pixelColor(x, y).name() == color
                                for x in range(image.width()) for y in range(image.height())))
        for i in range(12):
            self.page.dictionary_page.add_preset(f"Long preset {i}")
        self.app.processEvents()
        self.assertGreater(tabs.horizontalScrollBar().maximum(), 0)
        self.assertLessEqual(abs(tabs.plus.x() - tabs.bar.geometry().right() - 1), 4)
        self.assertTrue(tabs.viewport().rect().contains(tabs.plus.mapTo(tabs.viewport(), tabs.plus.rect().bottomRight())))
        tabs.bar.setCurrentIndex(0)
        self.app.processEvents()
        self.assertEqual(tabs.horizontalScrollBar().value(), 0)
