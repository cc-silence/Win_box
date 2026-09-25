"""Tooltip wrapping and native screen geometry with synthetic strings."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import unittest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QFont, QFontDatabase, QHelpEvent, QTextDocument
from PySide6.QtWidgets import QApplication, QTableWidget, QTableWidgetItem, QToolTip, QWidget
from modules.common_widgets.tooltip_policy import format_tooltip_text, install_tooltip_policy
from modules.ui_scale_manager import UiScaleManager


class TooltipPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")

    def setUp(self):
        self.widget = QWidget()
        self.widget.scale_manager = UiScaleManager()
        self.widget.resize(400, 240)
        self.widget.show()
        self.app.processEvents()
        self.policy = install_tooltip_policy(self.app)

    def tearDown(self):
        QToolTip.hideText()
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()

    def show_tip(self, widget, text, local=None):
        widget.setToolTip(text)
        screen = widget.screen().availableGeometry()
        position = screen.bottomRight() - QPoint(3, 3)
        event = QHelpEvent(QEvent.ToolTip, local or QPoint(2, 2), position)
        QApplication.sendEvent(widget, event)
        self.app.processEvents()
        labels = [w for w in self.app.topLevelWidgets() if w.objectName() == "qtooltip_label" and w.isVisible()]
        self.assertEqual(len(labels), 1)
        return labels[0], screen

    def test_rich_text_escapes_content_and_preserves_unicode(self):
        raw = "路径 <b>不是标签</b> & 密钥🔑 " * 12
        font = QFont("Microsoft YaHei", 12)
        html = format_tooltip_text(raw, 220, font)
        self.assertIn("&lt;b&gt;", html)
        self.assertIn("<br>", html)
        document = QTextDocument()
        document.setDefaultFont(font)
        document.setHtml(html)
        self.assertEqual(document.toPlainText().replace("\n", ""), raw)
        self.assertLessEqual(document.idealWidth(), 240)

    def test_native_tooltips_fit_screen_with_scale_and_long_paths(self):
        for light in (True, False):
            for scale in (100, 125, 150, 175):
                self.widget.scale_manager = UiScaleManager(scale)
                self.widget.setStyleSheet("QToolTip { color: %s; background: %s; padding: 0; }" %
                                          ("#172033" if light else "#f4f6f8",
                                           "#ffffff" if light else "#15181c"))
                for text in ("这是需要自动换行的鼠标悬停说明，保留全部文字内容。" * 5,
                             "C:/" + "LongPathWithoutSpaces/" * 8):
                    with self.subTest(light=light, scale=scale, path=text.startswith("C:")):
                        tip, screen = self.show_tip(self.widget, text + str(scale) + str(light))
                        self.assertTrue(screen.contains(tip.geometry()), (screen, tip.geometry()))
                        self.assertLessEqual(tip.width(), self.widget.scale_manager.px(360) + 30)
                        self.assertIn("<br>", QToolTip.text())
                        self.assertEqual(self.widget.toolTip(), text + str(scale) + str(light))

    def test_table_item_tooltip_uses_same_policy(self):
        table = QTableWidget(1, 1, self.widget)
        table.resize(350, 200)
        item = QTableWidgetItem("row")
        raw = "表格提示内容，需要换行。" * 12
        item.setToolTip(raw)
        table.setItem(0, 0, item)
        table.show()
        self.app.processEvents()
        point = table.visualItemRect(item).center()
        tip, screen = self.show_tip(table.viewport(), "", point)
        self.assertIn("表格提示", QToolTip.text())
        self.assertIn("<br>", QToolTip.text())
        self.assertEqual(item.toolTip(), raw)
        self.assertTrue(screen.contains(tip.geometry()))

    def test_installation_is_idempotent_and_startup_installs_it(self):
        self.assertIs(install_tooltip_policy(self.app), self.policy)
        source = Path("modules/desktop_shell/crack_application.py").read_text(encoding="utf-8")
        self.assertIn("install_tooltip_policy(app)", source)


if __name__ == "__main__":
    unittest.main()
