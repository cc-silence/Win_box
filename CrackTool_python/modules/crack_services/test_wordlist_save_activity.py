"""实际保存活动监督：慢保存可以结束，无进展和无限推进都有期限。"""

from dataclasses import replace
import multiprocessing
import threading
import time
import unittest
from unittest.mock import patch

from . import wordlist_work_activity as activity
from . import wordlist_process as isolated
from . import test_wordlist_process as fixtures
from .wordlist_operations import WordlistCancelled


def _slow_save(request, cancel, progress):
    """模拟每段均有真实完成回执的保存；总耗时大于单次无进展期限。"""
    if not cancel.wait(3):
        raise TimeoutError("cancel not delivered")
    for step in range(6):
        threading.Event().wait(.2)
        cancel.report_activity(dict(phase="save", steps=step + 1))
    raise WordlistCancelled("saved")


def _silent_save(request, cancel, progress):
    """模拟系统调用停止推进，必须有界回收。"""
    cancel.wait(3)
    threading.Event().wait(30)


class SaveActivityTests(unittest.TestCase):
    def test_continuous_activity_cannot_exceed_total_limit(self):
        saving = activity.SaveActivity()
        clock = [0.0]
        class Wake:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def wait(self, remaining):
                clock[0] += min(1, remaining)
                saving.last = clock[0]
        saving.condition = Wake()
        with patch.object(activity.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertFalse(saving.wait(2, 5))
        self.assertEqual(clock[0], 5)

    def test_sql_activity_is_work_driven_and_throttled(self):
        messages, clock = [], [0.0]
        with patch.object(activity.time, "monotonic", side_effect=lambda: clock[0]):
            work = activity.SqlActivity(messages.append)
            work.progress()
            self.assertEqual(messages, [])
            clock[0] = 2
            work.progress()
            self.assertEqual(messages[-1]["steps"], 20000)
            work.advance(force=True)
            self.assertEqual(messages[-1]["steps"], 20001)


class CompareSaveProcessTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.WordlistProcessTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.request = replace(self.case.request(), operation="compare",
            resume_dir=str(self.case.root / "out" / (".wordlist-resume-" + "e" * 32)))

    def tearDown(self):
        self.case.tearDown()

    def test_slow_cooperative_save_is_not_killed_at_initial_idle_deadline(self):
        messages = []
        def progress(value):
            messages.append(value)
            self.case.cancel.set()
        with patch.object(isolated, "_COMPARE_SAVE_IDLE_SECONDS", .7), \
                patch.object(isolated, "_COMPARE_SAVE_LIMIT_SECONDS", 5), \
                self.assertRaisesRegex(WordlistCancelled, "清理完成"):
            isolated.run_isolated(self.request, self.case.cancel, progress, _slow_save)
        self.assertEqual(len(messages), 1)

    def test_silent_save_is_reaped_and_checkpoint_not_deleted(self):
        from pathlib import Path
        stage = Path(self.request.resume_dir)
        stage.mkdir(parents=True)
        marker = stage / "sentinel"
        marker.write_bytes(b"retained checkpoint")
        started = time.monotonic()
        with patch.object(isolated, "_COMPARE_SAVE_IDLE_SECONDS", .5), \
                patch.object(isolated, "_COMPARE_SAVE_LIMIT_SECONDS", 3), \
                self.assertRaisesRegex(RuntimeError, "无实际进展"):
            isolated.run_isolated(self.request, self.case.cancel,
                                  lambda _: self.case.cancel.set(), _silent_save)
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(marker.read_bytes(), b"retained checkpoint")
