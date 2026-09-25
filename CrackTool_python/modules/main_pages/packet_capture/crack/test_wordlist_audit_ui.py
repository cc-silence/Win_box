"""保存核对文件选项从页面到配置、进程及结果的定向验收。"""

import os
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from . import test_wordlist_tools_ui as fixtures


class AuditOptionUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_pure_merge_and_split_hide_audit_without_losing_preference(self):
        case = fixtures.WordlistToolsUiTests()
        case.app = self.app
        case.setUp()
        try:
            tools = case.page().tools_page
            tools.save_removed.setChecked(True)
            for mode in ("concatenate", "split", "auto", "merge", "compare", "filter"):
                with self.subTest(mode=mode):
                    tools.operation.setCurrentIndex(tools.operation.findData(mode))
                    self.app.processEvents()
                    available = mode in ("auto", "merge", "compare", "filter")
                    self.assertEqual(tools.save_removed.isVisible(), available)
                    self.assertEqual(tools.save_removed.isEnabled(), available)
                    self.assertTrue(tools.save_removed.isChecked())
            for mode in ("concatenate", "split"):
                tools.operation.setCurrentIndex(tools.operation.findData(mode))
                rebuilt = case.page().tools_page
                self.assertTrue(rebuilt.save_removed.isHidden())
                self.assertTrue(rebuilt.save_removed.isChecked())
        finally:
            case.tearDown()

    def test_default_roundtrip_execution_and_disabled_modes(self):
        case = fixtures.WordlistToolsUiTests()
        case.app = self.app
        case.setUp()
        try:
            case.a.write_bytes(b"abcdefgh\nabcdefgh\nshort\n")
            tools = case.page().tools_page
            self.assertFalse(tools.save_removed.isChecked())
            tools.save_removed.setChecked(True)
            tools.filter_length.setChecked(True)
            self.assertTrue(case.manager.load()["crack"]["wordlist_tools"]["save_removed"])
            rebuilt = case.page().tools_page
            self.assertTrue(rebuilt.save_removed.isChecked())
            rebuilt.operation.setCurrentIndex(rebuilt.operation.findData("split"))
            self.assertFalse(rebuilt.save_removed.isEnabled())
            rebuilt.operation.setCurrentIndex(rebuilt.operation.findData("auto"))
            self.assertTrue(rebuilt.save_removed.isEnabled())
            rebuilt.start_button.click()
            case.wait_for(lambda: not case.owner.has_activity)
            self.assertEqual(case.service.snapshot["state"], "completed", case.service.snapshot)
            result = case.service.snapshot["result"]
            self.assertEqual(Path(result["duplicate_files_output"][0]).read_bytes(), b"abcdefgh\n")
            self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(), b"short\n")
            self.assertFalse(case.service.has_resume)
            self.assertTrue(case.page().tools_page.save_removed.isChecked())
        finally:
            case.tearDown()

    def test_compare_audit_filters_roundtrip_and_real_execution(self):
        case = fixtures.WordlistToolsUiTests()
        case.app = self.app
        case.setUp()
        try:
            case.a.write_bytes(b"reference0\n")
            case.b.write_bytes(b"reference0\npassword0\npassword0\nshort\n" + "汉字abcd12\n".encode())
            case.service.set_preferences(dict(case.service.preferences, operation="compare", targets=[str(case.b)]))
            tools = case.page().tools_page
            self.assertTrue(tools.save_removed.isEnabled())
            for key in ("save_removed", "filter_length", "filter_chinese", "compare_inner_dedup"):
                getattr(tools, key).setChecked(True)
                self.assertTrue(case.manager.load()["crack"]["wordlist_tools"][key])
            rebuilt = case.page().tools_page
            for key in ("save_removed", "filter_length", "filter_chinese", "compare_inner_dedup"):
                self.assertTrue(getattr(rebuilt, key).isChecked())
                self.assertTrue(getattr(rebuilt, key).isEnabled())
            rebuilt.start_button.click()
            self.assertFalse(rebuilt.save_removed.isEnabled())
            case.wait_for(lambda: not case.owner.has_activity)
            self.assertEqual(case.service.snapshot["state"], "completed", case.service.snapshot)
            result = case.service.snapshot["result"]
            self.assertEqual(Path(result["files"][0]).read_bytes(), b"password0\n")
            self.assertEqual(Path(result["duplicate_files_output"][0]).read_bytes(), b"reference0\npassword0\n")
            self.assertEqual(Path(result["filtered_files_output"][0]).read_bytes(), b"short\n" + "汉字abcd12\n".encode())
            self.assertTrue(rebuilt.save_removed.isEnabled())
        finally:
            case.tearDown()

    def test_new_checkpoint_restores_sources_progress_and_audit_then_continues(self):
        from modules.crack_services import wordlist_partition_input as intake
        from modules.crack_services.wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation
        case = fixtures.WordlistToolsUiTests()
        case.app = self.app
        case.setUp()
        owner = page = None
        try:
            case.a.write_bytes(b"".join(f"password{i:08d}\n".encode() for i in range(2000)))
            output = case.root / "out"
            stage = output / (".wordlist-resume-" + "a" * 32)
            request = WordlistRequest("auto", (str(case.a),), str(output), resume_dir=str(stage), save_removed=True)
            event = Event()
            original = intake.raw_records
            def rows(*args):
                for number, row in enumerate(original(*args), 1):
                    if number == 100:
                        event.set()
                    yield row
            with patch.object(intake, "raw_records", rows), self.assertRaises(WordlistCancelled):
                run_wordlist_operation(request, event, None)
            case.service.set_preferences(dict(case.service.preferences, inputs=[], output_dir=str(output),
                                              resume_dir=str(stage), save_removed=False))
            owner = fixtures.CrackService()
            owner.configure_state(case.manager)
            page = fixtures.CrackPage(owner, case.manager.load()["crack"])
            tools = page.tools_page
            self.assertEqual(tools.inputs.count(), 1)
            self.assertTrue(tools.save_removed.isChecked())
            self.assertFalse(tools.save_removed.isEnabled())
            self.assertEqual(tools.pause_button.text(), "继续")
            self.assertIn("已读取 99 行；保留数待去重", tools.status.text())
            self.assertGreater(owner.wordlist_tools.snapshot["current"], 0)
            self.assertEqual(owner.wordlist_tools.snapshot["total"], 10000)
            tools.memory_mb.setValue(256)
            tools.performance.setCurrentIndex(tools.performance.findData("high"))
            tools.pause_button.click()
            case.wait_for(lambda: not owner.has_activity)
            result = owner.wordlist_tools.snapshot["result"]
            self.assertEqual(result["output_lines"], 2000)
            self.assertTrue(result["duplicate_files_output"])
            self.assertFalse(owner.wordlist_tools.has_resume)
        finally:
            if owner is not None:
                owner.shutdown()
                case.wait_for(lambda: not owner.has_activity)
            if page is not None:
                page.dispose()
                page.close()
                page.deleteLater()
            if owner is not None:
                owner.deleteLater()
            case.tearDown()


if __name__ == "__main__":
    unittest.main()
