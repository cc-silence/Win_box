"""可控单调时钟与真实 Qt 窗口回归；所有电源调用均隔离。"""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from .background_job import CrackBackgroundJob
from .crack_service import CrackService, _CrackQueueWorker
from .models import CrackTarget


class CompletionActionTests(unittest.TestCase):
    """验证固定截止、真实结果回调、取消、实时选择与后台任务所有权。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = CrackService()
        self.action = self.service.completion_action
        maintenance = patch.object(self.service.cache_maintenance, "enqueue", return_value=None)
        maintenance.start()
        self.addCleanup(maintenance.stop)
        self.now = 100.0
        self.action.clock = lambda: self.now
        self.service.update_preferences({"after_action": "sleep", "auto_open_dir": False})
        self.service._last_options = {"after_action": "shutdown", "auto_open_dir": False}
        self.jobs = []
        self.start_patch = patch.object(CrackBackgroundJob, "start", lambda job: self.jobs.append(job))
        self.start_patch.start()
        self.power_patch = patch("modules.platform_services.windows_power.perform_power_action", return_value="mock power result")
        self.power = self.power_patch.start()

    def tearDown(self):
        self.service.shutdown()
        self.service.deleteLater()
        self.app.processEvents()
        self.power_patch.stop()
        self.start_patch.stop()

    def finish(self, **payload):
        self.service._on_queue_done(dict(cracked=0, failed=0, **payload))

    def advance(self, seconds):
        self.now += seconds
        # 使用真实 Qt timeout 连接，不等待墙钟 30 秒。
        self.action.timer.timeout.emit()
        self.app.processEvents()

    def test_initial_30_visible_nonmodal_cancel_at_20(self):
        self.finish()
        dialog = self.action.dialog
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.windowFlags() & Qt.WindowStaysOnTopHint)
        self.assertEqual(dialog.windowModality(), Qt.NonModal)
        self.assertIsNone(dialog.parent())
        self.assertIn("30", dialog.findChild(QLabel, "settingsHint").text())
        self.advance(10)
        self.assertIn("20", dialog.findChild(QLabel, "settingsHint").text())
        dialog.ok_button.click()
        self.advance(25)
        self.assertFalse(self.jobs)
        self.assertIsNone(self.action.dialog)
        self.assertFalse(self.action.timer.isActive())

    def wordlist_completed(self, action="shutdown"):
        tools = self.service.wordlist_tools
        tools.set_preferences(dict(tools.preferences, after_action=action))
        tools._snapshot.update(state="completed", error="", result={"files": ["synthetic.txt"]})
        self.action.start(action, source="wordlist")

    def test_wordlist_completion_uses_independent_choice_and_shared_power_worker(self):
        self.wordlist_completed()
        self.assertIn("字典", self.action.dialog.windowTitle())
        self.service.update_preferences({"after_action": "none"})
        self.advance(30)
        self.assertEqual(len(self.jobs), 1)
        job = self.jobs[0]
        self.assertEqual(job.arguments, ("shutdown",))
        self.assertEqual(job.power_source, "wordlist")
        self.assertFalse(job.cancel.is_set())
        self.service.update_preferences({"after_action": "sleep"})
        self.assertFalse(job.cancel.is_set())
        tools = self.service.wordlist_tools
        tools.set_preferences(dict(tools.preferences, after_action="none"))
        self.assertTrue(job.cancel.is_set())

    def test_wordlist_none_cancels_and_new_task_cancels_countdown(self):
        self.wordlist_completed()
        tools = self.service.wordlist_tools
        tools.set_preferences(dict(tools.preferences, after_action="none"))
        self.advance(30)
        self.assertFalse(self.jobs)
        self.service._task_generation += 1
        self.wordlist_completed()
        tools.activityChanged.emit()
        self.advance(30)
        self.assertFalse(self.jobs)

    def test_wordlist_completion_notice_precedes_sleep_and_shutdown_and_button_cancels(self):
        for choice in ("sleep", "shutdown"):
            self.service._task_generation += 1
            self.wordlist_completed(choice)
            dialog = self.action.dialog
            text = dialog.findChild(QLabel, "settingsHint").text()
            self.assertIn("字典处理已完成", text)
            self.assertIn("30", text)
            self.assertIn(self.action.LABELS[choice], text)
            self.assertTrue(dialog.isVisible())
            self.assertTrue(dialog.windowFlags() & Qt.WindowStaysOnTopHint)
            dialog.ok_button.click()
            self.advance(31)
            self.assertFalse(self.jobs)
            self.assertIsNone(self.action.deadline)

    def test_wordlist_failed_cancelled_paused_empty_or_other_activity_never_powers_off(self):
        tools = self.service.wordlist_tools
        for state in ("failed", "cancelled", "paused", "running"):
            self.service._task_generation += 1
            tools._snapshot.update(state=state, result={"files": ["synthetic.txt"]})
            self.action.start("shutdown", source="wordlist")
            self.assertIsNone(self.action.deadline)
        self.service._task_generation += 1
        tools._snapshot.update(state="completed", result={"files": []})
        self.action.start("shutdown", source="wordlist")
        self.assertIsNone(self.action.deadline)
        self.service._task_generation += 1
        self.service.handshake_conversion._worker = Mock()
        try:
            self.wordlist_completed()
            self.assertIsNone(self.action.deadline)
        finally:
            self.service.handshake_conversion._worker = None
        self.assertFalse(self.jobs)

    def test_results_and_countdown_follow_owner_without_page_parent(self):
        """通知保持在主窗口前面，换主窗口后仍有效，关闭结果仍清除明文。"""
        from modules.main_pages.packet_capture.crack.result_dialog import CrackResultDialog
        from modules.desktop_shell.resident_runtime import ResidentRuntime
        from types import SimpleNamespace
        owners = [QWidget(), QWidget()]
        page = QWidget(owners[0])
        runtime = SimpleNamespace(_timer=Mock(), main_window=None, _crack_service=self.service)
        try:
            ResidentRuntime.attach_main_window(runtime, owners[0])
            result = CrackResultDialog("synthetic", "synthetic password", "synthetic.txt")
            self.action.show_result(result)
            self.finish()
            countdown = self.action.dialog
            for dialog in (result, countdown):
                self.assertIsNone(dialog.parent())
                self.assertEqual(dialog.windowHandle().transientParent(), owners[0].windowHandle())
                self.assertEqual(bool(dialog.windowFlags() & Qt.WindowStaysOnTopHint), dialog is countdown)
                self.assertEqual(dialog.windowModality(), Qt.NonModal)
            page.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertTrue(result.isVisible())
            ResidentRuntime.attach_main_window(runtime, owners[1])
            for dialog in (result, countdown):
                self.assertEqual(dialog.windowHandle().transientParent(), owners[1].windowHandle())
            result.close()
            self.assertEqual(result.password_edit.text(), "")
            self.assertFalse(self.action.results)
            self.action.cancel()
        finally:
            self.action.shutdown()
            for owner in owners:
                owner.close()
                owner.deleteLater()

    def test_due_once_no_early_dispatch_or_rearming_duplicate_completion(self):
        self.finish()
        self.advance(29.999)
        self.assertFalse(self.jobs)
        self.advance(.001)
        self.advance(1)
        self.assertEqual(len(self.jobs), 1)
        job = self.jobs[0]
        job._run()
        self.app.processEvents()
        self.finish()
        self.advance(31)
        self.assertEqual(len(self.jobs), 1)
        self.power.assert_called_once_with("sleep", cancel_event=job.cancel)

    def test_current_choice_and_text_change_without_reset(self):
        self.finish()
        self.advance(10)
        for choice in ("shutdown", "hibernate"):
            self.service.update_preferences({"after_action": choice})
            self.assertEqual(self.action.deadline, 130)
            text = self.action.dialog.findChild(QLabel, "settingsHint").text()
            self.assertIn("20", text)
            self.assertIn(self.action.LABELS[choice], text)
        self.advance(20)
        self.assertEqual(self.jobs[0].arguments, ("hibernate",))

    def test_none_cancels_and_new_choice_does_not_rearm(self):
        self.finish()
        self.service.update_preferences({"after_action": "none"})
        self.service.update_preferences({"after_action": "shutdown"})
        self.advance(31)
        self.assertFalse(self.jobs)

    def test_initial_none_does_not_countdown(self):
        self.service.update_preferences({"after_action": "none"})
        self.finish()
        self.assertIsNone(self.action.dialog)
        self.assertFalse(self.action.timer.isActive())

    def test_close_stop_exit_each_cancel(self):
        for cancel in (lambda: self.action.dialog.close(), self.service.stop_async, self.service.shutdown):
            self.service._task_generation += 1
            self.finish()
            cancel()
            self.advance(31)
            self.assertFalse(self.jobs)
            self.assertIsNone(self.action.deadline)

    def test_deadline_runs_inside_nested_summary_loop(self):
        observations = []
        def notice(*_):
            observations.append((self.service.is_busy, self.action.dialog.isVisible()))
            loop = QEventLoop()
            QTimer.singleShot(0, lambda: self.advance(30))
            QTimer.singleShot(10, loop.quit)
            loop.exec()
            observations.append(len(self.jobs))
        self.service.taskFinishedNotice.connect(notice)
        self.finish()
        self.assertEqual(observations, [(False, True), 1])

    def test_nested_password_notice_does_not_defer_queue_finalization(self):
        target = CrackTarget(hash_file="test", source="test.cap", status="running")
        self.service.snapshot = replace(self.service.snapshot, targets=(target,), task_state="running")
        self.service._write_password_file = Mock(return_value="result.txt")
        observed = []
        def notice(*_):
            self.service._on_queue_done({"cracked": 1})
            observed.append(self.service.is_busy)
            self.advance(30)
        self.service.passwordFound.connect(notice)
        self.service._on_target_done({"index": 0, "cracked": True, "password": "synthetic"})
        self.assertEqual(observed, [False])
        self.assertEqual(len(self.jobs), 1)

    def test_real_password_result_path_single_window_and_saved_file(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from modules.main_pages.packet_capture.crack.result_dialog import CrackResultDialog
        with tempfile.TemporaryDirectory() as root:
            self.service._last_options.update(output_dir=root)
            target = CrackTarget(hash_file="test", source="test.cap", status="running", ssid="synthetic")
            self.service.snapshot = replace(self.service.snapshot, targets=(target,), task_state="running")
            worker = _CrackQueueWorker(self.service, "", (0,), (), "", self.service._last_options)
            self.service._worker = worker
            host = Mock(crack_service=self.service)
            self.service.passwordFound.connect(lambda *args: PacketCapturePage._show_crack_password(host, *args))
            notices = []
            self.service.taskFinishedNotice.connect(lambda *args: notices.append(args))
            with patch.object(CrackResultDialog, "exec", side_effect=AssertionError("modal result")):
                self.service._on_target_done({"index": 0, "cracked": True, "password": "one-pass"})
                self.service._on_queue_done({"cracked": 1})
            self.assertFalse(notices)
            self.assertFalse(self.service.is_busy)
            self.assertEqual(len(self.action.results), 1)
            dialog = next(iter(self.action.results))
            self.assertEqual(dialog.password_edit.text(), "one-pass")
            self.assertEqual(dialog.windowModality(), Qt.NonModal)
            self.assertFalse(self.service._found_passwords)
            self.assertIn("one-pass", Path(self.service.snapshot.targets[0].result_file).read_text(encoding="utf-8"))
            self.assertNotIn("one-pass", repr(self.service.saved_targets_snapshot()))
            self.action.dialog.ok_button.click()
            self.assertTrue(dialog.isVisible())
            dialog.close()
            self.assertEqual(dialog.password_edit.text(), "")
            self.assertFalse(self.action.results)
            target = self.service.snapshot.targets[0]
            Path(target.result_file).unlink()
            self.assertEqual(self.service.password_for_display(target), "one-pass")

    def test_real_summary_nonmodal_does_not_stop_countdown(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from modules.common_widgets.common_dialogs import MessageDialog
        host = Mock(crack_service=self.service)
        self.service.taskFinishedNotice.connect(lambda *args: PacketCapturePage._show_crack_result_notice(host, *args))
        with patch.object(MessageDialog, "exec", side_effect=AssertionError("modal summary")):
            self.finish()
        self.assertEqual(len(self.action.results), 1)
        self.advance(30)
        self.assertEqual(len(self.jobs), 1)

    def test_new_background_takeover_cancels_even_if_finishes_early(self):
        self.finish()
        self.service._start_background("probe", ("fake",))
        self.service._on_background_done(self.jobs[0])
        self.advance(31)
        self.assertEqual([job.kind for job in self.jobs], ["probe"])

    def test_new_queue_takeover_cancels(self):
        self.finish()
        target = CrackTarget(hash_file="test", source="test.cap", selected=True)
        self.service.snapshot = replace(self.service.snapshot, targets=(target,))
        with patch.object(_CrackQueueWorker, "start"):
            self.assertTrue(self.service.start_async({"compute_mode": "cpu", "after_action": "sleep",
                "selected_dictionary_presets": ["default"],
                "dictionary_presets": [{"id": "default", "name": "Default",
                    "dictionaries": [{"path": "fake.txt", "enabled": True}]}]}))
        self.advance(31)
        self.assertFalse(self.jobs)
        self.service._on_queue_done({"cancelled": True})

    def test_wordlist_startup_cancels_before_activity_notice(self):
        from .wordlist_tools_service import _WordlistWorker
        self.finish()
        # snapshotChanged 先于 activityChanged，到期检查也必须看见已登记的 worker。
        self.service.wordlist_tools.snapshotChanged.connect(lambda _: self.advance(30))
        with patch.object(_WordlistWorker, "start"):
            self.assertTrue(self.service.wordlist_tools._start_request(object(), "test"))
        self.assertFalse(self.jobs)
        self.service.wordlist_tools._worker.cancelled = True
        self.service.wordlist_tools._on_finished()

    def test_reserved_power_prevents_wordlist_and_conversion_start(self):
        self.finish()
        self.advance(30)
        for tool in (self.service.wordlist_tools, self.service.handshake_conversion):
            self.assertFalse(tool._start_request(object(), "test"))
            self.assertFalse(tool.is_busy)

    def test_busy_auxiliary_at_completion_skips(self):
        self.service.wordlist_tools._worker = Mock()
        self.finish()
        self.assertIsNone(self.action.dialog)
        self.service.wordlist_tools._worker = None

    def test_error_cancel_state_write_failure_and_unfinished_skip(self):
        for reason in ("error", "cancelled", "state", "write", "unfinished"):
            self.service._task_generation += 1
            self.service._state_error = "failed" if reason == "state" else ""
            self.service._write_failures = int(reason == "write")
            if reason == "unfinished":
                target = CrackTarget(hash_file="test", source="test.cap", status="pending")
                self.service.snapshot = replace(self.service.snapshot, targets=(target,))
                self.service._worker = _CrackQueueWorker(self.service, "", (0,), (), "", {})
            self.finish(**({"error": "failed"} if reason == "error" else {"cancelled": reason == "cancelled"}))
            self.assertIsNone(self.action.dialog, reason)
        self.assertFalse(self.jobs)

    def test_latest_provider_at_due_and_error_are_safe(self):
        values = {"after_action": "sleep"}
        self.service.set_preferences_provider(lambda: values)
        self.finish()
        values["after_action"] = "hibernate"
        self.advance(30)
        self.assertEqual(self.jobs[0].arguments, ("hibernate",))
        self.service._on_background_done(self.jobs[0])
        self.service._task_generation += 1
        self.finish()
        self.service.set_preferences_provider(Mock(side_effect=RuntimeError("unavailable")))
        self.advance(30)
        self.assertEqual(len(self.jobs), 1)
        self.assertIsNone(self.action.dialog)

    def test_none_in_dispatch_notification_cancels_background_call(self):
        self.finish()
        def changed(_):
            if self.service._background_job is not None:
                self.service.update_preferences({"after_action": "none"})
        self.service.snapshotChanged.connect(changed)
        self.advance(30)
        self.jobs[0]._run()
        self.power.assert_not_called()

    def test_fallback_reason_survives_background_completion(self):
        self.power.return_value = "S4 unavailable; used sleep"
        messages = []
        self.service.messageGenerated.connect(lambda text, level: messages.append(text))
        self.finish()
        self.advance(30)
        self.jobs[0]._run()
        self.app.processEvents()
        self.assertIn(self.power.return_value, messages)

    def test_shutdown_uses_zero_os_delay_after_ui_deadline(self):
        from modules.platform_services import windows_power
        # 恢复真实平台函数，但将系统命令整个替换，绝不改变机器状态。
        self.power_patch.stop()
        with patch.object(windows_power, "is_windows", return_value=True), \
                patch.object(windows_power, "subprocess_creationflags", return_value=0), \
                patch.object(windows_power.subprocess, "run") as run:
            windows_power.perform_power_action("shutdown", Event(), shutdown_delay=0)
        self.assertEqual(run.call_args.args[0], ["shutdown", "/s", "/t", "0"])


if __name__ == "__main__":
    unittest.main()
