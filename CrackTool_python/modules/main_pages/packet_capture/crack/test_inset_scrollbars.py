"""信息与字典来源共用滑条的主题、端部留白和自动隐藏回归。"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider, QTreeWidgetItem
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.main_pages.info_panel import InfoPanel
from modules.main_pages.base_page_styles import dark_base_page_stylesheet, light_base_page_stylesheet
from .crack_settings_page import DictionaryListWidget, DictionaryTableWidget


class InsetScrollbarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_all_information_variants_and_dictionary_views_match(self):
        for light in (False, True):
            stylesheet = light_base_page_stylesheet("", None) if light else dark_base_page_stylesheet(None)
            views = [InfoPanel(floating_zoom_controls=value) for value in (False, True)]
            views += [DictionaryListWidget(None, lambda paths: True),
                      DictionaryTableWidget(None, lambda paths: True)]
            try:
                for widget in views:
                    widget.setStyleSheet(stylesheet)
                    widget.resize(480, 300)
                    if isinstance(widget, InfoPanel):
                        area = widget.info_box
                        area.setPlainText("\n".join("synthetic line " + str(i) for i in range(100)))
                    elif isinstance(widget, DictionaryListWidget):
                        area = widget
                        area.addItems(["synthetic dictionary " + str(i) for i in range(100)])
                    else:
                        area = widget
                        for i in range(100):
                            QTreeWidgetItem(area, [str(i), "100", "synthetic"])
                    widget.show()
                    self.app.processEvents()
                    bar = area.verticalScrollBar()
                    self.assertIsInstance(bar, AutoHideScrollBar)
                    self.assertGreater(bar.maximum(), 0)
                    width = area.viewport().width()
                    for position in (bar.minimum(), bar.maximum()):
                        bar.setValue(position)
                        option = QStyleOptionSlider()
                        bar.initStyleOption(option)
                        rect = bar.style().subControlRect(QStyle.CC_ScrollBar, option,
                                                         QStyle.SC_ScrollBarSlider, bar)
                        self.assertGreaterEqual(rect.top(), 20)
                        self.assertLessEqual(rect.bottom(), bar.height() - 21)
                    bar._reveal_temporarily()
                    self.assertTrue(bar._revealed)
                    bar._mouse_inside = False
                    bar._dragging = False
                    bar._hide_if_idle()
                    self.assertFalse(bar._revealed)
                    self.assertEqual(bar._fade_animation.endValue(), 0.0)
                    self.app.processEvents()
                    self.assertEqual(width, area.viewport().width())
                    self.assertFalse(widget.grab().isNull())
            finally:
                for widget in views:
                    widget.close()
                    widget.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()

