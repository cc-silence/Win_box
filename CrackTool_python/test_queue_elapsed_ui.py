"""进度面板读取队列总时间，不再读取当前信号或预设的耗时。"""
import unittest
from dataclasses import replace
from unittest.mock import patch
import test_visual_shell as visual_fixtures
from modules.crack_services.models import CrackTarget, CrackProgress


class QueueElapsedUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        visual_fixtures.VisualShellTests.setUpClass()

    def test_switch_target_preserves_total_and_hidden_page_stops_refresh(self):
        f = visual_fixtures.VisualShellTests()
        f.setUp()
        try:
            service = f.service
            work = f.window.page.crack_tab.work_page
            now = [100.0]
            service._queue_elapsed_clock.clock = lambda: now[0]
            service._queue_elapsed_clock.start(10)
            first = CrackTarget(target_id="a", hash_file="a.22000", elapsed_seconds=2)
            second = CrackTarget(target_id="b", hash_file="b.22000", elapsed_seconds=1)
            service.snapshot = replace(service.snapshot, task_state="running", targets=(first, second))
            with patch.object(service, "_persist_targets", return_value=True):
                service._on_target_started("a")
                self.assertEqual(work._status_values["elapsed"].text(), "0 时 1 分 30 秒")
                now[0] = 130
                service._on_target_started("b")
                self.assertEqual(work._status_values["elapsed"].text(), "0 时 2 分 0 秒")
                self.assertEqual(service.snapshot.targets[1].elapsed_seconds, 0)
                service._on_progress({"paused": True, "active_at": 130})
                now[0] = 500
                work._tick_elapsed()
                self.assertEqual(work._status_values["elapsed"].text(), "0 时 2 分 0 秒")
                self.assertFalse(work._elapsed_timer.isActive())
                service._on_progress({"paused": False, "active_at": 500})
                now[0] = 510
                work._tick_elapsed()
                self.assertEqual(work._status_values["elapsed"].text(), "0 时 2 分 10 秒")
                self.assertTrue(work._elapsed_timer.isActive())
                f.window.page.crack_tab.tabs.setCurrentIndex(1)
                f.app.processEvents()
                self.assertFalse(work._elapsed_timer.isActive())
                service._queue_elapsed_clock.finish(520)
                now[0] = 900
                work._tick_elapsed()
                self.assertEqual(work._status_values["elapsed"].text(), "0 时 2 分 20 秒")
        finally:
            f.service.snapshot = replace(f.service.snapshot, task_state="idle")
            f.tearDown()
            f.doCleanups()
