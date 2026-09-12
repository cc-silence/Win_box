"""字典提示、按钮和转换入口的定向验收，仅操作临时文件。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QLabel

from modules.config_manager import ConfigManager
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.crack_service import CrackService
from modules.crack_services.test_handshake_conversion import classic, packets
from modules.dialog_theme import build_base_stylesheet
from ..capture_page_styles import CapturePageStyleManager
from .conversion_page import ConversionPage
from .dictionary_import_dialog import DictionaryDuplicateDialog
from .wordlist_tools_page import WordlistToolsPage


class RequestedUiCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.owner = CrackService()
        self.owner.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        self.pages = []

    def tearDown(self):
        self.owner.shutdown()
        self.wait_idle()
        for page in self.pages:
            if hasattr(page, "dispose"):
                page.dispose()
            page.close()
            page.deleteLater()
        self.owner.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.tmp.cleanup()

    def wait_idle(self):
        deadline = time.monotonic() + 5
        while self.owner.has_activity and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertFalse(self.owner.has_activity)

    def test_duplicate_dialog_four_columns_spacing_green_skip_and_choices(self):
        suspects = [{"path": str(self.root / "new.txt"), "size": 312,
                     "matches": [str(self.root / "old.txt")],
                     "match_details": [{"preset": "Other", "path": str(self.root / "old.txt")}]}]
        for light in (False, True):
            for index in range(3):
                dialog = DictionaryDuplicateDialog(suspects, lambda: True)
                self.pages.append(dialog)
                dialog.setStyleSheet(build_base_stylesheet(ConfigManager(), light_theme=light,
                    theme_name="light.qss" if light else "dark.qss"))
                dialog.show()
                self.app.processEvents()
                self.assertEqual(dialog.table.columnCount(), 4)
                self.assertEqual(dialog.table.topLevelItem(0).text(3), suspects[0]["matches"][0])
                self.assertIn("字节大小完全相同", dialog.description.text())
                self.assertLess(len(dialog.description.text()), 70)
                self.assertGreaterEqual(dialog.description.font().pointSizeF(), 11)
                for left, right in zip(dialog.buttons, dialog.buttons[1:]):
                    self.assertGreaterEqual(right.x() - left.geometry().right() - 1, 8)
                color = dialog.buttons[0].palette().color(QPalette.Button)
                self.assertGreater(color.green(), color.red())
                dialog.table.topLevelItem(0).setCheckState(0, Qt.Checked)
                dialog.buttons[index].click()
                self.assertEqual(dialog.accepted_paths, set() if index == 0 else {suspects[0]["path"]})

    def test_wordlist_order_and_plain_two_level_help_keep_operation_keys(self):
        page = WordlistToolsPage(self.owner)
        self.pages.append(page)
        self.assertEqual([page.operation.itemText(i) for i in range(5)],
                         ["多文件自动去重", "合并去重", "字典对比", "字典合并", "字典拆分"])
        expected = ["auto", "merge", "compare", "concatenate", "split"]
        self.assertEqual([page.operation.itemData(i) for i in range(5)], expected)
        for row, key in enumerate(expected):
            page.operation.setCurrentIndex(row)
            self.assertEqual(self.owner.wordlist_tools.preferences["operation"], key)
            self.assertTrue(page.rules.text())
            self.assertTrue(page.rules_detail.text())
            self.assertNotEqual(page.rules.objectName(), page.rules_detail.objectName())
            self.assertNotIn("BOM", page.rules.text() + page.rules_detail.text())
            if key == "compare":
                self.assertIn("另存", page.rules_detail.text())
                self.assertIn("均不修改", page.rules_detail.text())
        self.assertFalse(any("独立进程处理文件" in label.text() for label in page.findChildren(QLabel)))

    def conversion_page(self):
        source = self.root / "input.cap"
        source.write_bytes(classic(packets(False)))
        service = self.owner.handshake_conversion
        service.set_preferences(dict(inputs=[str(source)], output_dir=str(self.root / "out")))
        page = ConversionPage(self.owner)
        self.pages.append(page)
        page.resize(1100, 650)
        page.splitter.setSizes([850, 250])
        page.setStyleSheet(CapturePageStyleManager(SimpleNamespace(scale_manager=None))._capture_stylesheet(True))
        page.show()
        self.app.processEvents()
        return page, service

    @staticmethod
    def isolated(request, cancel, progress, operation):
        return operation(request, cancel, progress)

    def test_conversion_starts_without_manual_probe_and_cards_share_row(self):
        page, service = self.conversion_page()
        self.assertEqual(page.input_card.findChild(QLabel, "captureGroupTitle").text(), "添加握手包")
        self.assertEqual(page.input_card.y(), page.format_card.y())
        self.assertLess(page.input_card.geometry().right(), page.format_card.x())
        self.assertTrue(page.start_button.isEnabled())
        self.assertFalse(page.stop_button.isEnabled())
        self.assertTrue(all(box.isEnabled() for box in page.formats.values()))
        page.formats["hccapx"].setChecked(True)
        with patch("modules.crack_services.wordlist_tools_service.run_isolated", self.isolated):
            page.start_button.click()
            self.assertTrue(page.stop_button.isEnabled())
            self.wait_idle()
        self.assertEqual(service.snapshot["state"], "completed", service.snapshot)
        self.assertEqual(len(service.snapshot["result"]["files"]), 2)
        self.assertTrue(page.open_button.isEnabled())

    def test_probe_is_check_only_and_reports_failed_source_details(self):
        page, service = self.conversion_page()
        source = self.root / "input.cap"
        source.write_bytes(b"bad capture")
        with patch("modules.crack_services.wordlist_tools_service.run_isolated", self.isolated):
            page.probe_button.click()
            self.assertEqual(service.snapshot["phase"], "检查中")
            self.wait_idle()
        result = service.snapshot["result"]
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["files"], ())
        self.assertFalse((self.root / "out").exists())
        reason = result["sources"][0]["detail"]
        self.assertTrue(any(source.name in text and reason in text for _, text, _ in service.messages))
        self.assertFalse(any("转换中" in text for _, text, _ in service.messages))


if __name__ == "__main__":
    unittest.main()
