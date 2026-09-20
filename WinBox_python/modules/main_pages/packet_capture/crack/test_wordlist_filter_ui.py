"""独立过滤模式的配置、按钮、恢复回放及真实后台执行验收。"""

from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from . import test_wordlist_tools_ui as fixtures
from modules.crack_services import wordlist_filter as filtering
from modules.crack_services.wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation
from modules.crack_services.wordlist_tools_service import WordlistToolsService, _WordlistWorker


class FilterUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = fixtures.QApplication.instance() or fixtures.QApplication([])

    def setUp(self):
        self.case = fixtures.WordlistToolsUiTests()
        self.case.app = self.app
        self.case.setUp()

    def tearDown(self):
        self.case.tearDown()

    def test_mode_roundtrip_rules_and_real_worker(self):
        case = self.case
        case.a.write_bytes(b"abcdefgh\nabcdefgh\nshort\n" + "汉字abcdef\n".encode())
        tools = case.page().tools_page
        tools.operation.setCurrentIndex(tools.operation.findData("filter"))
        tools.filter_length.setChecked(True)
        tools.filter_chinese.setChecked(True)
        tools.save_removed.setChecked(True)
        saved = case.manager.load()["crack"]["wordlist_tools"]
        self.assertEqual(saved["operation"], "filter")
        self.assertTrue(saved["filter_length"] and saved["filter_chinese"])
        self.assertTrue(tools.dedup_keep_large.isHidden())
        self.assertTrue(tools.target_card.isHidden())
        self.assertEqual(tools.save_removed.text(), "保存过滤内容（用于核对）")
        rebuilt = case.page().tools_page
        self.assertEqual(rebuilt.operation.currentData(), "filter")
        rebuilt.start_button.click()
        self.assertTrue(rebuilt.pause_button.isEnabled())
        self.assertTrue(case.service.has_resume)
        self.assertFalse(rebuilt.filter_length.isEnabled())
        self.assertFalse(rebuilt.save_removed.isEnabled())
        case.wait_for(lambda: not case.owner.has_activity)
        self.assertEqual(case.service.snapshot["state"], "completed", case.service.snapshot)
        result = case.service.snapshot["result"]
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"abcdefgh\nabcdefgh\n")
        self.assertEqual(result["filtered_lines"], 2)
        self.assertEqual(len(result["filtered_files_output"]), 1)
        self.assertFalse(case.service.has_resume)
        rebuilt.operation.setCurrentIndex(rebuilt.operation.findData("auto"))
        self.assertFalse(rebuilt.dedup_keep_large.isHidden())
        self.assertEqual(rebuilt.save_removed.text(), "保存重复及过滤内容（用于核对）")

    def test_restart_restores_input_list_progress_and_continue_uses_real_worker(self):
        case = self.case
        case.a.write_bytes(b"short\nabcdefgh\n" * 10)
        output = case.root / "out"
        stage = output / (".wordlist-resume-" + "a" * 32)
        request = WordlistRequest("filter", (str(case.a),), str(output),
                                 resume_dir=str(stage), filter_length=True, memory_mb=128)
        event, original = Event(), filtering.raw_records
        def rows(*args):
            with closing(original(*args)) as source:
                for number, row in enumerate(source, 1):
                    if number == 10:
                        event.set()
                    yield row
        with patch.object(filtering, "_BATCH_ROWS", 4), patch.object(filtering, "raw_records", rows):
            with self.assertRaises(WordlistCancelled):
                run_wordlist_operation(request, event, None)
        case.service.set_preferences(dict(operation="auto", inputs=[], output_dir=str(output), resume_dir=""))
        owner = fixtures.CrackService()
        page = None
        try:
            owner.configure_state(case.manager)
            page = fixtures.CrackPage(owner, case.manager.load()["crack"])
            tools, service = page.tools_page, owner.wordlist_tools
            self.assertEqual(tools.operation.currentData(), "filter")
            self.assertEqual(tools.inputs.count(), 1)
            self.assertEqual(Path(tools.inputs.item(0).data(fixtures.Qt.UserRole)), case.a)
            self.assertEqual(tools.pause_button.text(), "继续")
            self.assertTrue(tools.pause_button.isEnabled())
            self.assertGreater(service.snapshot["current"], 0)
            self.assertIn("已读取 8 行", tools.status.text())
            self.assertIn("规则过滤 4 行", tools.status.text())
            tools.memory_mb.setValue(256)
            tools.performance.setCurrentIndex(tools.performance.findData("high"))
            tools.pause_button.click()
            case.wait_for(lambda: not owner.has_activity)
            self.assertEqual(service.snapshot["state"], "completed", service.snapshot)
            self.assertEqual(Path(service.snapshot["result"]["files"][0]).read_bytes(), b"abcdefgh\n" * 10)
            self.assertFalse(stage.exists())
        finally:
            owner.shutdown()
            case.wait_for(lambda: not owner.has_activity)
            if page is not None:
                page.dispose()
                page.close()
                page.deleteLater()
            owner.deleteLater()

    def test_filter_logs_do_not_repeat_live_progress(self):
        worker = _WordlistWorker(WordlistRequest("filter", ()), None)
        service = SimpleNamespace(_worker=worker, _snapshot={"state": "running"},
            _running_title="过滤中", snapshot={}, log=Mock(), snapshotChanged=Mock())
        for number in range(50):
            WordlistToolsService._on_progress(service, worker,
                dict(phase="过滤并保存结果", current=number, total=10000, detail="progress-only"))
        self.assertEqual(service.log.call_count, 1)
        self.assertNotIn("progress-only", service.log.call_args.args[0])

    def test_no_rules_does_not_leave_a_bogus_paused_task(self):
        case = self.case
        case.service.set_preferences(dict(case.service.preferences, operation="filter",
                                         filter_length=False, filter_chinese=False))
        with self.assertRaisesRegex(ValueError, "至少勾选"):
            case.service.start_async()
        self.assertFalse(case.service.has_resume)
        self.assertFalse(case.service.has_running_task)

    def test_filter_controls_in_both_themes_and_window_widths(self):
        case = self.case
        page = case.page()
        tools = page.tools_page
        tools.operation.setCurrentIndex(tools.operation.findData("filter"))
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            for width in (760, 1100):
                page.resize(width, 720)
                self.app.processEvents()
                self.assertTrue(tools.filter_length.isVisible())
                self.assertTrue(tools.filter_chinese.isVisible())
                self.assertTrue(tools.save_removed.isVisible())
                self.assertTrue(tools.dedup_keep_large.isHidden())
                self.assertTrue(tools.target_card.isHidden())
                self.assertEqual(tools.input_card.mapTo(tools.content, tools.input_card.rect().bottomRight()).y(),
                                 tools.options_card.mapTo(tools.content, tools.options_card.rect().bottomRight()).y())
                self.assertFalse(page.grab().isNull())


if __name__ == "__main__":
    unittest.main()
