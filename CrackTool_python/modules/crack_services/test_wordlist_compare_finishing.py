"""对比任务收尾：真实 Windows 档位、暂停换档和参考编码异常通知。"""

from contextlib import closing
from dataclasses import replace
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject

from . import wordlist_compare as compare
from .wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation
from .wordlist_process import ProcessCancellation, run_isolated
from .wordlist_summary import reference_encoding_notice, skipped_summary
from .wordlist_tools_service import WordlistToolsService, _WordlistWorker


def _pause_reference(request, cancel, callback):
    """真实子进程内在参考读取中合作暂停，只保存已经完成的批次。"""
    original = compare.raw_records
    def rows(item, control, offset=0):
        with closing(original(item, control, offset)) as records:
            for number, row in enumerate(records, 1):
                if str(item[0]) in request.inputs and number == 10:
                    cancel.set()
                yield row
    with patch.object(compare, "_BATCH_ROWS", 4), patch.object(compare, "raw_records", rows):
        return run_wordlist_operation(request, cancel, callback)


def _observe_resume(request, cancel, callback):
    """记录后台真实恢复位置，不修改执行或调度策略。"""
    original, offsets = compare.raw_records, []
    def rows(item, control, offset=0):
        offsets.append((str(item[0]), offset))
        yield from original(item, control, offset)
    with patch.object(compare, "raw_records", rows):
        result = run_wordlist_operation(request, cancel, callback)
    result["tested_offsets"] = offsets
    return result


class CompareFinishingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.reference, self.target = self.root / "ref.txt", self.root / "target.txt"
        self.reference.write_bytes(b"reference\n")
        self.target.write_bytes(b"reference\nkeepword\n")
        self.request = WordlistRequest("compare", (str(self.reference),), str(self.root / "out"),
                                       targets=(str(self.target),), memory_mb=16)

    def bad_reference(self):
        self.reference.write_bytes(b"\xef\xbb\xbf" + b"ref00000\n\xff\n" * 10)

    @unittest.skipUnless(os.name == "nt", "Windows priority classes")
    def test_real_compare_process_obeys_all_three_priority_classes(self):
        for mode, priority in (("low", 0x40), ("balanced", 0x4000), ("high", 0x20)):
            with self.subTest(mode=mode):
                result = run_isolated(replace(self.request, performance=mode), ProcessCancellation(), lambda _: None)
                self.assertEqual(result["priority_class"], priority)
                self.assertNotEqual(result["worker_pid"], os.getpid())
                self.assertEqual(Path(result["files"][0]).read_bytes(), b"keepword\n")

    def test_reference_and_target_encoding_counts_are_separate(self):
        self.bad_reference()
        self.target.write_bytes(b"ref00000\n\xff\nkeepword\n")
        result = run_wordlist_operation(replace(self.request, filter_length=True), None, None)
        self.assertEqual(result["reference_skipped_lines"], 10)
        self.assertEqual((result["skipped_lines"], result["input_lines"], result["output_lines"],
                          result["duplicate_lines"]), (1, 3, 1, 1))
        detail = result["reference_line_issues"][str(self.reference)]
        self.assertEqual(detail["sample_lines"], list(range(2, 21, 2)))
        self.assertEqual(detail["skipped_lines"], 10)
        self.assertEqual(Path(result["files"][0]).read_bytes(), b"keepword\n")
        self.assertIn("参考字典另有 10 行", skipped_summary(result))

    @unittest.skipUnless(os.name == "nt", "Windows priority classes")
    def test_pause_then_change_priority_preserves_offset_and_error_details(self):
        self.bad_reference()
        stage = self.root / "out" / (".wordlist-resume-" + "c" * 32)
        request = replace(self.request, performance="low", resume_dir=str(stage))
        messages = []
        with self.assertRaises(WordlistCancelled):
            run_isolated(request, ProcessCancellation(), messages.append, _pause_reference)
        self.assertIn("CPU 优先级 64", messages[0]["detail"])
        resumed = replace(request, performance="high", memory_mb=128)
        result = run_isolated(resumed, ProcessCancellation(), lambda _: None, _observe_resume)
        self.assertEqual(result["priority_class"], 0x20)
        self.assertEqual(result["tested_offsets"][0],
                         (str(self.reference), 3 + len(b"ref00000\n\xff\n") * 4))
        self.assertEqual(result["reference_skipped_lines"], 10)
        self.assertEqual(result["reference_line_issues"][str(self.reference)]["sample_lines"],
                         list(range(2, 21, 2)))

    def test_reference_warning_survives_completion_countdown_and_zero_is_silent(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        for bad in (False, True):
            if bad:
                self.bad_reference()
            result = run_wordlist_operation(self.request, None, None)
            for countdown in (False, True):
                owner = QObject()
                owner.completion_action = SimpleNamespace(start=Mock(), source="wordlist",
                                                         deadline=123 if countdown else None)
                owner.taskFinishedNotice = Mock()
                service = WordlistToolsService(owner)
                worker = _WordlistWorker(self.request, service)
                worker.result = result
                service._worker = worker
                service._snapshot["state"] = "running"
                service._on_finished()
                if bad:
                    owner.taskFinishedNotice.emit.assert_called_once()
                    text = owner.taskFinishedNotice.emit.call_args.args[1]
                    self.assertIn(str(self.reference), text)
                    self.assertIn("跳过 10 行", text)
                    self.assertIn("目标中对应的密码可能保留", text)
                    self.assertIn("行号示例：2、4", text)
                    self.assertIn("参考字典跳过 10 行", service.snapshot["detail"])
                else:
                    owner.taskFinishedNotice.emit.assert_not_called()
                owner.deleteLater()
        app.processEvents()

    def test_old_checkpoint_missing_details_is_reported_without_inventing_them(self):
        message = reference_encoding_notice(dict(reference_skipped_lines=12,
            reference_line_issues={"ref.txt": dict(skipped_lines=2, sample_lines=[15, 17])}))
        self.assertIn("其中 10 行来自旧检查点", message)
        self.assertIn("15、17", message)
        self.assertEqual(reference_encoding_notice(dict(reference_skipped_lines=0)), "")


if __name__ == "__main__":
    unittest.main()

