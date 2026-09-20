"""对比字典按钮对齐、选项换行和运行中只读滚动验收。"""

from types import SimpleNamespace
import os
from pathlib import Path
import unittest

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent, QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QListWidgetItem, QStyle, QStyleOptionSlider
from . import test_wordlist_tools_ui as fixtures


class CompareControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = fixtures.QApplication.instance() or fixtures.QApplication([])
        font_path = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts/msyh.ttc"
        if font_path.is_file():
            QFontDatabase.addApplicationFont(str(font_path))

    def setUp(self):
        self.case = fixtures.WordlistToolsUiTests()
        self.case.app = self.app
        self.case.setUp()
        self.case.service.set_preferences(dict(self.case.service.preferences,
            operation="compare", targets=[str(self.case.b)]))
        self.page = self.case.page()
        self.page.setFont(QFont("Microsoft YaHei", 9))
        self.tools = self.page.tools_page

    def tearDown(self):
        self.case.service._worker = None
        self.case.service._preferences["resume_dir"] = ""
        self.case.tearDown()

    def test_responsive_checkbox_and_aligned_buttons_in_both_themes(self):
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        tools = self.tools
        for light in (False, True):
            self.page.setStyleSheet(styles._capture_stylesheet(light))
            for font_size in (9, 12):
                font = self.page.font()
                font.setPointSize(font_size)
                self.page.setFont(font)
                for width, left_width in ((1180, 850), (1850, 1450), (1180, 850)):
                    self.page.resize(width, 850)
                    tools.splitter.setSizes([left_width, width - left_width])
                    for _ in range(4):
                        self.app.processEvents()
                    check = tools.compare_inner_dedup
                    wrapped = check.width() < check.sizeHint().width()
                    self.assertEqual("\n" in check.text(), wrapped)
                    self.assertGreaterEqual(check.height(), check.heightForWidth(check.width()))
                    self.assertGreaterEqual(check.width(), check.minimumSizeHint().width())
                    target_button = tools.targets.action_buttons[0]
                    left_button = tools.inputs.action_buttons[0]
                    y = target_button.mapTo(tools, target_button.rect().center()).y()
                    left_y = left_button.mapTo(tools, left_button.rect().center()).y()
                    self.assertLessEqual(abs(y - left_y), 1, (font_size, width, y, left_y))
                    self.assertLessEqual(abs(check.mapTo(tools, check.rect().center()).y() - y), 1)
                    last = tools.targets.action_buttons[-1]
                    self.assertGreater(check.x(), last.geometry().right())
                    self.assertTrue(tools.target_card.rect().contains(check.geometry()))
                    self.assertFalse(self.page.grab().isNull())
                    if width == 1850:
                        self.assertFalse(wrapped)

    def test_running_and_paused_lists_scroll_but_cannot_be_modified(self):
        tools, service = self.tools, self.case.service
        self.page.resize(1300, 800)
        tools.splitter.setSizes([950, 350])
        for view in (tools.inputs, tools.targets):
            for index in range(100):
                item = QListWidgetItem(f"dictionary-{index:03d}.txt", view)
                item.setData(Qt.UserRole, str(self.case.b))
        for state in ("running", "paused"):
            service._worker = SimpleNamespace() if state == "running" else None
            service._preferences["resume_dir"] = "checkpoint"
            tools.apply_snapshot(dict(service.snapshot, state=state))
            self.app.processEvents()
            self.assertFalse(tools.compare_inner_dedup.isEnabled())
            for key in ("inputs", "targets"):
                view = getattr(tools, key)
                self.assertTrue(view.isEnabled())
                self.assertFalse(view.can_edit())
                bar = view.verticalScrollBar()
                self.assertTrue(bar.isEnabled())
                self.assertGreater(bar.maximum(), 0)
                bar.setValue(0)
                self.app.sendEvent(view.viewport(), QEvent(QEvent.Enter))
                option = QStyleOptionSlider()
                bar.initStyleOption(option)
                handle = bar.style().subControlRect(QStyle.CC_ScrollBar, option, QStyle.SC_ScrollBarSlider, bar)
                QTest.mousePress(bar, Qt.LeftButton, pos=handle.center())
                QTest.mouseMove(bar, QPoint(handle.center().x(), bar.height() - 20))
                QTest.mouseRelease(bar, Qt.LeftButton, pos=QPoint(handle.center().x(), bar.height() - 20))
                self.assertGreater(bar.value(), 0)
                count = view.count()
                view.setCurrentRow(0)
                QTest.keyClick(view, Qt.Key_Delete)
                tools._clear_inputs(key)
                self.assertEqual(view.count(), count)
                self.assertFalse(tools._append_paths(key, [str(self.case.b)]))
                for button in view.action_buttons:
                    self.assertFalse(button.isEnabled())
                mime = QMimeData()
                mime.setUrls([QUrl.fromLocalFile(str(self.case.b))])
                event = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                view.dropEvent(event)
                self.assertFalse(event.isAccepted())
                self.assertEqual(view.count(), count)


if __name__ == "__main__":
    unittest.main()
