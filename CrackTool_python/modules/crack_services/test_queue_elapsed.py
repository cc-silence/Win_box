"""队列总用时独立累计、暂停排除、终局冻结及新任务归零。"""
import unittest
from .queue_elapsed import QueueElapsed


class QueueElapsedTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.elapsed = QueueElapsed(lambda: self.now)

    def test_start_counts_preparation_and_monotonic_running_time(self):
        self.assertIsNone(self.elapsed.elapsed())
        self.elapsed.start()
        self.now = 35
        self.assertEqual(self.elapsed.elapsed(), 25)
        self.assertTrue(self.elapsed.running)

    def test_pause_and_rest_excluded_without_resetting_budget(self):
        self.elapsed.start()
        self.now = 30
        self.elapsed.set_paused(True)
        self.now = 100
        self.elapsed.set_paused(True)
        self.assertEqual(self.elapsed.elapsed(), 20)
        self.assertFalse(self.elapsed.running)
        self.elapsed.set_paused(False)
        self.now = 110
        self.elapsed.set_paused(False)
        self.assertEqual(self.elapsed.elapsed(), 30)

    def test_finish_freezes_and_next_start_resets(self):
        self.elapsed.start()
        self.now = 45
        self.elapsed.finish()
        self.now = 500
        self.elapsed.finish()
        self.elapsed.set_paused(False)
        self.assertEqual(self.elapsed.elapsed(), 35)
        self.assertFalse(self.elapsed.running)
        self.elapsed.start()
        self.assertEqual(self.elapsed.elapsed(), 0)
        self.now += 5
        self.assertEqual(self.elapsed.elapsed(), 5)

    def test_finish_during_rest_preserves_actual_running_total(self):
        self.elapsed.start(10)
        self.elapsed.set_paused(True, 40)
        self.elapsed.finish(100)
        self.assertEqual(self.elapsed.elapsed(500), 30)
