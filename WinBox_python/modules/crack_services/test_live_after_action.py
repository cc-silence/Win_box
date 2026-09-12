"""完成后操作实时设置与主线程重入边界；电源动作全部替换。"""

import os
import unittest
from dataclasses import replace
from threading import get_ident
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QEvent

from .background_job import CrackBackgroundJob
from .crack_service import CrackService
from .models import CrackTarget


class LiveAfterActionTests(unittest.TestCase):
    """以真实 QObject 信号模拟结果弹窗嵌套事件及动作启动通知。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = CrackService()
        self.now = 100.0
        self.service.completion_action.clock = lambda: self.now
        self.service._last_options = {"after_action": "shutdown"}
        self.service.update_preferences({"after_action": "shutdown"})
        self.addCleanup(self.service.deleteLater)
        self.started = []
        self.start_patch = patch.object(CrackBackgroundJob, "start", lambda job: self.started.append(job))
        self.start_patch.start()
        self.addCleanup(self.start_patch.stop)
        self.addCleanup(self.service.shutdown)

    def tearDown(self):
        # 手动执行 fake worker 也会排队 completed，先交付再删除服务。
        self.app.sendPostedEvents(None, QEvent.MetaCall)

    def finish(self, **payload):
        self.service._on_queue_done(dict(cracked=0, failed=0, **payload))
        self.expire()

    def expire(self):
        """按新契约越过 UI 截止时间，原测试继续核实实际后台提交。"""
        self.now += 30
        self.service.completion_action.timer.timeout.emit()

    def test_two_changes_inside_result_notice_use_last_value(self):
        def notice(*_):
            self.service.update_preferences({"after_action": "sleep"})
            self.service.update_preferences({"after_action": "hibernate"})
        self.service.taskFinishedNotice.connect(notice)
        self.finish()
        self.assertEqual(self.started[0].arguments, ("hibernate",))

    def test_password_notice_finalizes_queue_and_reads_both_later_changes(self):
        target = CrackTarget(hash_file="test", source="test.cap", status="running")
        self.service.snapshot = replace(self.service.snapshot, targets=(target,), current_index=0, task_state="running")
        self.service._write_password_file = Mock(return_value="result.txt")
        def password_notice(*_):
            self.service._on_queue_done({"cracked": 1, "failed": 0})
            self.assertFalse(self.service.is_busy)
            self.assertIsNotNone(self.service.completion_action.deadline)
            self.assertFalse(self.started)
            self.service.update_preferences({"after_action": "sleep"})
            self.service.update_preferences({"after_action": "none"})
        self.service.passwordFound.connect(password_notice)
        self.service._on_target_done({"index": 0, "cracked": True, "password": "synthetic"})
        self.expire()
        self.assertIsNone(self.service.completion_action.deadline)
        self.assertFalse(self.started)

    def test_empty_latest_preferences_do_not_restore_old_power_choice(self):
        self.service.update_preferences({})
        self.finish()
        self.assertFalse(self.started)

    def test_failed_live_provider_skips_power(self):
        self.service.set_preferences_provider(Mock(side_effect=RuntimeError("disposed")))
        self.finish()
        self.assertFalse(self.started)

    def test_none_during_notice_never_falls_back_to_start_options(self):
        def notice(*_):
            self.service.update_preferences({"after_action": "sleep"})
            self.service.update_preferences({"after_action": "none"})
        self.service.taskFinishedNotice.connect(notice)
        self.finish()
        self.assertFalse(self.started)

    def test_provider_reads_main_thread_latest_after_modal_and_dispose_fallback(self):
        values = {"after_action": "sleep"}
        threads = []
        def provider():
            threads.append(get_ident())
            return values
        self.service.set_preferences_provider(provider)
        self.service.taskFinishedNotice.connect(lambda *_: values.update(after_action="hibernate"))
        self.finish()
        self.assertEqual(self.started[0].arguments, ("hibernate",))
        self.assertEqual(set(threads), {get_ident()})
        self.service._background_job = None
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        self.service.set_preferences_provider(None)
        self.service._task_generation += 1
        self.service._run_after_action()
        self.expire()
        self.assertEqual(self.started[-1].arguments, ("hibernate",))

    def test_reserves_slot_before_notifications_and_none_cancels_pending_call(self):
        attempts = []
        def changed(_):
            if self.service._background_job is not None:
                attempts.append(self.service.start_async({"compute_mode": "cpu"}))
                self.service.update_preferences({"after_action": "none"})
        self.service.snapshotChanged.connect(changed)
        self.finish()
        self.assertEqual(attempts, [False])
        self.assertTrue(self.started[0].cancel.is_set())
        with patch("modules.platform_services.windows_power.perform_power_action") as power:
            self.started[0]._run()
        power.assert_not_called()

    def test_new_background_task_during_notice_invalidates_old_completion(self):
        self.service.taskFinishedNotice.connect(lambda *_: self.service._start_background("probe", ("fake",)))
        self.finish()
        self.assertEqual([job.kind for job in self.started], ["probe"])

    def test_new_task_already_finished_during_notice_still_invalidates_completion(self):
        def notice(*_):
            self.service._start_background("probe", ("fake",))
            job = self.started[0]
            self.service._on_background_done(job)
        self.service.taskFinishedNotice.connect(notice)
        self.finish()
        self.assertEqual([job.kind for job in self.started], ["probe"])

    def test_provider_changes_to_none_at_final_dispatch_check(self):
        self.service.set_preferences_provider(Mock(side_effect=[
            {"after_action": "sleep"}, {"after_action": "sleep"}, {"after_action": "none"}]))
        self.finish()
        self.assertTrue(self.started[0].cancel.is_set())
        with patch("modules.platform_services.windows_power.perform_power_action") as power:
            self.started[0]._run()
        power.assert_not_called()

    def test_platform_result_string_is_displayed_without_assuming_requested_action(self):
        self.finish()
        job = self.started[0]
        job.result = "hibernate unavailable; used sleep"
        messages = []
        self.service.messageGenerated.connect(lambda text, _level: messages.append(text))
        self.service._on_background_done(job)
        self.assertIn(job.result, messages)

    def test_natural_only_no_error_cancel_shutdown_or_write_failure(self):
        for reason in ("error", "cancelled", "shutdown", "write", "state"):
            with self.subTest(reason=reason):
                self.service._shutting_down = reason == "shutdown"
                self.service._write_failures = int(reason == "write")
                self.service._state_error = "write failed" if reason == "state" else ""
                self.finish(**({"error": "failed"} if reason == "error" else {"cancelled": reason == "cancelled"}))
                self.assertFalse(self.started)

    def test_wordlist_activity_before_dispatch_cancels_reserved_power(self):
        def changed(_):
            if self.service._background_job is not None:
                self.service.wordlist_tools = Mock(is_busy=True)
        self.service.snapshotChanged.connect(changed)
        self.finish()
        self.assertTrue(self.started[0].cancel.is_set())


if __name__ == "__main__":
    unittest.main()
