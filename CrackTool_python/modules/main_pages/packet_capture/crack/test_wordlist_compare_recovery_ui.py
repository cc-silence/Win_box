"""对比检查点恢复两侧名单、页面继续按钮与可修改资源选项。"""

from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from . import test_wordlist_tools_ui as fixtures
from modules.crack_services import wordlist_compare as compare
from modules.crack_services.wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation
from modules.crack_services.wordlist_tools_service import WordlistToolsService, _WordlistWorker


class CompareRecoveryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = fixtures.QApplication.instance() or fixtures.QApplication([])

    def test_orphan_restores_both_lists_resources_and_continues_real_worker(self):
        self._orphan_restores_and_continues(False)

    def test_orphan_restores_audit_option_and_continues_real_worker(self):
        self._orphan_restores_and_continues(True)

    def _orphan_restores_and_continues(self, save_removed):
        case = fixtures.WordlistToolsUiTests()
        case.app = self.app
        case.setUp()
        owner = page = None
        try:
            case.a.write_bytes(b"reference\n")
            case.b.write_bytes(b"".join(f"password{i:06d}\n".encode() for i in range(100)))
            output = case.root / "out"
            stage = output / (".wordlist-resume-" + "a" * 32)
            request = WordlistRequest("compare", (str(case.a),), str(output),
                targets=(str(case.b),), resume_dir=str(stage), memory_mb=128,
                compare_inner_dedup=True, save_removed=save_removed)
            event, original = Event(), compare.raw_records
            def rows(item, control, offset=0):
                with closing(original(item, control, offset)) as records:
                    for number, row in enumerate(records, 1):
                        if item[0] == case.b and number == 10:
                            event.set()
                        yield row
            with patch.object(compare, "_BATCH_ROWS", 4), patch.object(compare, "raw_records", rows):
                with self.assertRaises(WordlistCancelled):
                    run_wordlist_operation(request, event, None)
            case.service.set_preferences(dict(operation="auto", inputs=[], targets=[],
                                              output_dir=str(output), resume_dir=""))
            owner = fixtures.CrackService()
            owner.configure_state(case.manager)
            page = fixtures.CrackPage(owner, case.manager.load()["crack"])
            tools, service = page.tools_page, owner.wordlist_tools
            self.assertEqual(tools.operation.currentData(), "compare")
            self.assertEqual(tools.inputs.count(), 1)
            self.assertEqual(tools.targets.count(), 1)
            self.assertEqual(Path(tools.inputs.item(0).data(fixtures.Qt.UserRole)), case.a)
            self.assertEqual(Path(tools.targets.item(0).data(fixtures.Qt.UserRole)), case.b)
            self.assertEqual(tools.pause_button.text(), "继续")
            self.assertTrue(tools.pause_button.isEnabled())
            self.assertTrue(tools.compare_inner_dedup.isChecked())
            self.assertEqual(tools.save_removed.isChecked(), save_removed)
            self.assertFalse(tools.save_removed.isEnabled())
            self.assertGreater(service.snapshot["current"], 1000)
            self.assertIn("已读取 8 行", tools.status.text())
            tools.memory_mb.setValue(256)
            tools.performance.setCurrentIndex(tools.performance.findData("high"))
            self.assertEqual(service.preferences["memory_mb"], 256)
            self.assertEqual(service.preferences["performance"], "high")
            tools.pause_button.click()
            case.wait_for(lambda: not owner.has_activity)
            self.assertEqual(service.snapshot["state"], "completed", service.snapshot)
            result = service.snapshot["result"]
            self.assertEqual(Path(result["files"][0]).read_bytes(), case.b.read_bytes())
            self.assertEqual(len(result["duplicate_files_output"]), int(save_removed))
            self.assertEqual(len(result["filtered_files_output"]), int(save_removed))
            self.assertFalse(service.has_resume)
            self.assertFalse(stage.exists())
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

    def test_non_resumable_modes_do_not_offer_nonfunctional_pause(self):
        case = fixtures.WordlistToolsUiTests()
        case.app = self.app
        case.setUp()
        try:
            tools = case.page().tools_page
            for mode in ("split", "concatenate", "compare", "auto", "merge"):
                resumable = mode in ("compare", "auto", "merge")
                case.service._preferences["resume_dir"] = "checkpoint" if resumable else ""
                case.service._worker = SimpleNamespace()
                snapshot = dict(case.service.snapshot, state="running")
                tools.apply_snapshot(snapshot)
                self.assertEqual(tools.pause_button.isEnabled(), resumable, mode)
                case.service._worker = None
                case.service._preferences["resume_dir"] = ""
        finally:
            case.service._worker = None
            case.service._preferences["resume_dir"] = ""
            case.tearDown()

    def test_compare_progress_logs_only_stage_and_file_boundaries(self):
        worker = _WordlistWorker(WordlistRequest("compare", ()), None)
        service = SimpleNamespace(_worker=worker, _snapshot={"state": "running"},
            _running_title="比对中", snapshot={}, log=Mock(), snapshotChanged=Mock())
        for number in range(50):
            WordlistToolsService._on_progress(service, worker,
                dict(phase="对比并保存结果", stages=("对比并保存结果",), current=number,
                     total=10000, detail="progress-only"))
        self.assertEqual(service.log.call_count, 1)
        self.assertNotIn("progress-only", service.log.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
