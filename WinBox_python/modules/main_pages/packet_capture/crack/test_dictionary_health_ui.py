"""字典来源标红、主题绘制和清除回归；不读取用户字典。"""

from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QStyleOptionViewItem
from modules.crack_services.dictionary_availability import path_key
from .test_dictionary_readonly_native import DictionaryReadonlyNativeTests


class DictionaryHealthTests(DictionaryReadonlyNativeTests):
    """继承只读输入验证，同时检查真实主题下的行文字和原图标。"""

    def test_red_rows_clear_and_preserve_icons_in_both_themes(self):
        view = self.page.dict_list
        view.add_source("C:/synthetic/wordlist.txt", metadata={"folder": False, "size": 12})
        item = view.topLevelItem(0)
        root = Path(__file__).resolve().parents[4]
        for theme in ("dark", "light"):
            self.page.setStyleSheet((root / "themes" / "page_partials" / f"packet_capture_{theme}.qss").read_text(encoding="utf-8"))
            self.app.processEvents()
            icon = item.icon(0).cacheKey()
            self.service.dictionary_availability.update_health({path_key(item.data(0, Qt.UserRole)): "source unavailable"})
            self.app.processEvents()
            option = QStyleOptionViewItem()
            view.itemDelegate().initStyleOption(option, view.indexFromItem(item))
            expected = view.itemDelegate().semantic.palette().color(QPalette.WindowText)
            self.assertGreater(expected.red(), expected.green())
            self.assertEqual(option.palette.color(QPalette.Text), expected)
            self.assertTrue(item.data(0, Qt.UserRole + 4))
            self.assertEqual(item.icon(0).cacheKey(), icon)
            self.busy()
            self.assertTrue(view.isEnabled())
            image = view.viewport().grab().toImage()
            rect = view.visualItemRect(item)
            red_pixels = sum(image.pixelColor(x, y).red() > image.pixelColor(x, y).green() * 1.5
                             for x in range(40, min(rect.right(), 220))
                             for y in range(max(0, rect.top()), min(image.height(), rect.bottom())))
            self.assertGreater(red_pixels, 10)
            self.service.dictionary_availability.clear()
            cleared = QStyleOptionViewItem()
            view.itemDelegate().initStyleOption(cleared, view.indexFromItem(item))
            self.assertFalse(item.data(0, Qt.UserRole + 4))
            self.assertNotEqual(cleared.palette.color(QPalette.Text), expected)
            self.assertFalse(item.icon(0).isNull())
            self.busy("idle")
