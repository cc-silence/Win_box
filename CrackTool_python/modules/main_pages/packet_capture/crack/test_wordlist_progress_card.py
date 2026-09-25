"""进度卡片复用主题、空间提示布局及恢复行数的离屏验收。"""

import os
from pathlib import Path
from types import SimpleNamespace
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QFrame
from . import test_wordlist_tools_ui as fixtures


class ProgressCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        font = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts/msyh.ttc"
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))

    def test_theme_frame_storage_hint_and_scrollable_statistics(self):
        case = fixtures.WordlistToolsUiTests()
        case.app = self.app
        case.setUp()
        try:
            page = case.page()
            tools = page.tools_page
            styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
            self.assertIsInstance(tools.status_pane, QFrame)
            self.assertEqual(tools.status_pane.objectName(), "captureCard")
            self.assertEqual(tools.status_scroll.objectName(), "captureScrollArea")
            self.assertFalse(tools.status.autoFillBackground())
            self.assertFalse(tools.status_scroll.viewport().autoFillBackground())
            self.assertEqual(tools.status_scroll.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
            self.assertIn("6 GB", tools.storage_hint.text())
            self.assertTrue(tools.storage_hint.wordWrap())
            for light in (False, True):
                page.setStyleSheet(styles._capture_stylesheet(light))
                for width in (760, 1100):
                    page.resize(width, 720)
                    self.app.processEvents()
                    self.assertFalse(tools.storage_hint.isHidden())
                    self.assertTrue(tools.options_card.rect().contains(tools.storage_hint.geometry()))
                    minimum = tools.storage_hint.heightForWidth(tools.storage_hint.width())
                    self.assertGreaterEqual(tools.storage_hint.height(), minimum)
                    tools.apply_snapshot(dict(case.service.snapshot, state="running",
                        phase="去重中", current=5000, total=10000,
                        detail="分区去重\n已读取 1,000 行；暂计保留 700 行\n耗时 0 时 1 分 2 秒"))
                    self.assertIn("暂计保留 700 行", tools.status.text())
                    self.assertTrue(tools.status.text().endswith("耗时 0 时 1 分 2 秒"))
                    self.assertFalse(page.grab().isNull())
            for mode in ("compare", "split", "concatenate", "merge", "auto", "compare", "split"):
                tools.operation.setCurrentIndex(tools.operation.findData(mode))
                self.app.processEvents()
                hidden = mode in ("split", "concatenate")
                self.assertEqual(tools.storage_hint.isHidden(), hidden)
                self.assertEqual(tools._options_desc.isHidden(), hidden)
                if mode in ("auto", "merge"):
                    self.assertIn("6 GB", tools.storage_hint.text())
        finally:
            case.tearDown()


if __name__ == "__main__":
    unittest.main()
