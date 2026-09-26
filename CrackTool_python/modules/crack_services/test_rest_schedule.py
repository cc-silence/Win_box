"""虚拟时钟覆盖休息状态机，并用短合成 CPU 任务核实实际停算与继续。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import time
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock
from PySide6.QtCore import QObject, Signal, QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from .rest_schedule import RestSchedule
from .hashcat_runner import HashcatPlan
from .native_cpu_runner import NativeCpuRunner
from .test_native_cpu import fixture


class Owner(QObject):
    progress = Signal(dict)
    message = Signal(str, str)

    def __init__(self):
        super().__init__()
        self._cancel = Event()
        self.events = []
        self.messages = []
        self.progress.connect(self.events.append)
        self.message.connect(lambda text, level: self.messages.append(text))

    def runner_request_stop(self):
        self._cancel.set()
        self.schedule.close()
        if self.runner is not None:
            self.runner.request_stop()


class RestScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.now = 0.0
        self.owner = Owner()
        self.schedule = self.owner.schedule = RestSchedule(self.owner, 1, 1, lambda: self.now)
        self.runner = self.owner.runner = SimpleNamespace(gate=Event(), request_pause=Mock(return_value=True), request_stop=Mock())
        self.schedule._ready(self.runner)

    def tearDown(self):
        self.schedule.close()
        self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def report(self, **payload):
        self.schedule._report(self.runner, payload, self.now)

    def due(self):
        self.report(phase_id="job:compute")
        self.now += 60
        self.schedule._deadline()
        self.runner.request_pause.assert_called_with(True)

    def test_counts_preparation_but_waits_for_safe_pause_and_ack(self):
        self.report(phase_id="prepare")
        self.now = 60
        self.schedule._deadline()
        self.assertEqual(self.schedule.worked, 60)
        self.runner.request_pause.assert_not_called()
        self.assertFalse(self.schedule.deadline.isActive())
        self.now = 200
        self.report(phase_id="job:compute")
        self.runner.request_pause.assert_called_once_with(True)
        self.assertIsNone(self.schedule.rest_until)
        self.now = 203
        self.report(paused=True)
        self.assertEqual(self.schedule.rest_until, 263)
        self.now = 263
        self.schedule._deadline()
        self.runner.request_pause.assert_called_with(False)
        self.assertIsNone(self.schedule.active_since)
        self.report(paused=False)
        self.assertEqual(self.schedule.active_since, 263)

    def test_manual_pause_prevents_auto_resume(self):
        self.due()
        self.report(paused=True)
        self.schedule.manual_pause(True)
        self.now += 500
        self.schedule._deadline()
        self.assertEqual(self.runner.request_pause.call_count, 1)
        self.assertIsNone(self.schedule.rest_until)
        self.schedule.manual_pause(False)
        self.runner.request_pause.assert_called_with(False)

    def test_early_continue_waits_for_pending_pause(self):
        self.due()
        self.schedule.manual_pause(False)
        self.assertEqual(self.runner.request_pause.call_count, 1)
        self.report(paused=True)
        self.runner.request_pause.assert_called_with(False)
        self.assertIsNone(self.schedule.rest_until)

    def test_manual_pause_during_resume_is_not_overridden(self):
        self.due()
        self.report(paused=True)
        self.schedule.manual_pause(False)
        self.schedule.manual_pause(True)
        self.report(paused=False)
        self.runner.request_pause.assert_called_with(True)
        self.report(paused=True)
        self.assertIsNone(self.schedule.rest_until)
        self.assertTrue(self.schedule.manual)

    def test_work_accumulates_and_next_runner_waits_at_boundary(self):
        self.report(phase_id="first:compute")
        self.now = 35
        self.schedule._finished(self.runner, self.now)
        second = SimpleNamespace(gate=Event(), request_pause=Mock(return_value=True), request_stop=Mock())
        self.schedule._ready(second)
        self.runner = second
        self.report(phase_id="second:compute")
        self.now = 65
        self.schedule._finished(second, self.now)
        third = SimpleNamespace(gate=Event(), request_pause=Mock(return_value=True), request_stop=Mock())
        self.schedule._ready(third)
        self.assertFalse(third.gate.is_set())
        self.assertEqual(self.schedule.rest_until, 125)
        self.now = 125
        self.schedule._deadline()
        self.assertTrue(third.gate.is_set())
        third.request_pause.assert_not_called()

    def test_cancel_rest_or_wait_never_restarts(self):
        self.due()
        self.report(paused=True)
        self.owner.runner_request_stop()
        calls = self.runner.request_pause.call_count
        self.now += 1000
        self.schedule._deadline()
        self.assertEqual(self.runner.request_pause.call_count, calls)
        self.assertFalse(self.schedule.deadline.isActive())

    def test_missing_ack_or_rejected_pause_stops_queue(self):
        self.due()
        self.now += 16
        self.schedule._deadline()
        self.assertTrue(self.owner._cancel.is_set())
        self.assertTrue(self.owner.messages)

    def test_late_ready_after_cancel_is_released_without_execution(self):
        self.owner.runner_request_stop()
        runner = SimpleNamespace(gate=Event())
        self.schedule._ready(runner)
        self.assertTrue(runner.gate.is_set())

    def test_manual_pause_preserves_accumulated_compute_budget(self):
        self.report(phase_id="job:compute")
        self.now = 20
        self.schedule.manual_pause(True)
        self.report(paused=True)
        self.now = 200
        self.schedule.manual_pause(False)
        self.report(paused=False)
        self.assertEqual(self.schedule.worked, 20)
        self.now = 240
        self.schedule._deadline()
        self.runner.request_pause.assert_called_with(True)

    def test_quick_manual_pause_continue_does_not_reset_budget(self):
        self.report(phase_id="job:compute")
        self.now = 20
        self.schedule.manual_pause(True)
        self.schedule.manual_pause(False)
        self.report(paused=True)
        self.report(paused=False)
        self.assertEqual(self.schedule.worked, 20)

    def test_finished_engine_does_not_cause_false_pause_failure(self):
        self.report(phase_id="job:compute")
        self.runner.finished_event = Event()
        self.runner.finished_event.set()
        self.now = 60
        self.schedule._deadline()
        self.runner.request_pause.assert_not_called()
        self.assertFalse(self.owner._cancel.is_set())
        self.schedule._finished(self.runner, self.now)
        next_runner = SimpleNamespace(gate=Event(), request_pause=Mock(return_value=True))
        self.schedule._ready(next_runner)
        self.assertFalse(next_runner.gate.is_set())

    def test_result_query_counts_runtime_but_never_pauses_finished_engine(self):
        self.report(phase_id="job:compute")
        self.now = 25
        self.report(event="execution_finished", phase_id="job:finalize")
        self.assertEqual(self.schedule.worked, 25)
        self.assertEqual(self.schedule.active_since, 25)
        self.assertTrue(self.schedule.deadline.isActive())
        self.now = 100
        self.schedule._deadline()
        self.schedule._finished(self.runner, self.now)
        self.assertEqual(self.schedule.worked, 100)
        self.runner.request_pause.assert_not_called()
        self.assertFalse(self.owner._cancel.is_set())

    def test_process_exits_between_pause_check_and_request(self):
        finished = [False]
        self.runner.pause_target_finished = lambda: finished[0]
        def refuse_after_exit(paused):
            finished[0] = True
            return False
        self.runner.request_pause.side_effect = refuse_after_exit
        self.due()
        self.assertFalse(self.owner._cancel.is_set())
        self.assertEqual(self.schedule.pending, "")
        self.assertFalse(self.schedule.deadline.isActive())

    def test_process_exits_before_pause_ack_deadline(self):
        self.due()
        self.runner.pause_target_finished = lambda: True
        self.now += 16
        self.schedule._deadline()
        self.assertFalse(self.owner._cancel.is_set())
        self.assertEqual(self.schedule.pending, "")
        self.assertFalse(self.schedule.deadline.isActive())

    def test_running_process_rejected_pause_still_stops_queue(self):
        self.runner.pause_target_finished = lambda: False
        self.runner.request_pause.return_value = False
        self.due()
        self.assertTrue(self.owner._cancel.is_set())
        self.assertTrue(self.owner.messages)

    def test_live_enable_counts_from_enable_not_queue_start(self):
        self.schedule.update_settings(False, 1, 1)
        self.report(phase_id="job:compute")
        self.now = 300
        self.schedule.update_settings(True, 1, 1)
        self.assertEqual(self.schedule.worked, 0)
        self.assertEqual(self.schedule.active_since, 300)
        self.schedule._report(self.runner, {"phase_id": "job:compute"}, 280)
        self.assertEqual(self.schedule.active_since, 300)
        self.now = 359
        self.schedule._deadline()
        self.runner.request_pause.assert_not_called()
        self.now = 360
        self.schedule._deadline()
        self.runner.request_pause.assert_called_once_with(True)

    def test_disabled_policy_keeps_no_work_timer(self):
        self.schedule.update_settings(False, 1, 1)
        self.report(phase_id="job:compute")
        self.now = 500
        self.report(phase_id="job:compute")
        self.assertEqual(self.schedule.worked, 0)
        self.assertFalse(self.schedule.deadline.isActive())
        self.schedule._deadline()
        self.runner.request_pause.assert_not_called()

    def test_disable_auto_rest_resumes_and_preserves_manual_pause(self):
        self.due()
        self.report(paused=True)
        self.schedule.update_settings(False, 1, 1)
        self.runner.request_pause.assert_called_with(False)
        self.assertIsNone(self.schedule.rest_until)
        self.report(paused=False)
        self.assertFalse(self.schedule.deadline.isActive())
        self.schedule.manual_pause(True)
        self.report(paused=True)
        calls = self.runner.request_pause.call_count
        self.schedule.update_settings(True, 2, 2)
        self.schedule.update_settings(False, 2, 2)
        self.assertEqual(self.runner.request_pause.call_count, calls)
        self.assertTrue(self.schedule.manual)

    def test_disable_pending_pause_waits_for_ack(self):
        self.due()
        self.schedule.update_settings(False, 1, 1)
        self.assertEqual(self.runner.request_pause.call_count, 1)
        self.assertTrue(self.schedule.deadline.isActive())
        self.report(paused=True)
        self.runner.request_pause.assert_called_with(False)
        self.assertIsNone(self.schedule.rest_until)
        self.report(paused=False)
        self.assertFalse(self.schedule.deadline.isActive())

    def test_live_duration_uses_confirmed_rest_start(self):
        self.due()
        self.report(paused=True)
        self.now = 80
        self.schedule.update_settings(True, 1, 2)
        self.assertEqual(self.schedule.rest_until, 180)
        self.now = 120
        self.schedule._deadline()
        self.assertEqual(self.runner.request_pause.call_count, 1)
        self.now = 180
        self.schedule._deadline()
        self.runner.request_pause.assert_called_with(False)

    def test_live_interval_keeps_elapsed_work_and_unchanged_save_does_not_reset(self):
        self.report(phase_id="job:compute")
        self.now = 30
        self.schedule.update_settings(True, 2, 1)
        self.assertEqual(self.schedule.worked, 30)
        self.now = 60
        self.schedule.update_settings(True, 2, 1)
        self.assertEqual(self.schedule.active_since, 30)
        self.schedule.update_settings(True, 1, 1)
        self.schedule._deadline()
        self.runner.request_pause.assert_called_with(True)

    def test_live_changes_after_stop_never_restart(self):
        self.due()
        self.report(paused=True)
        self.owner.runner_request_stop()
        calls = self.runner.request_pause.call_count
        self.schedule.update_settings(False, 1, 1)
        self.schedule.update_settings(True, 1, 1)
        self.assertEqual(self.runner.request_pause.call_count, calls)
        self.assertFalse(self.schedule.deadline.isActive())

    def test_real_cpu_rest_halts_counters_then_resumes(self):
        self.schedule.close()
        self.owner.schedule = self.schedule = RestSchedule(self.owner, 1, 1)
        self.schedule.interval = 0.03
        self.schedule.duration = 0.12
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "input.22000"
            source.write_text(fixture(), encoding="ascii")
            dictionary = root / "input.txt"
            dictionary.write_bytes(b"incorrect\n" * 100)
            plan = HashcatPlan(hash_file=str(source), dictionaries=(str(dictionary),),
                               cpu_only=True, cpu_threads=1, session_dir=root / "session")
            runner = self.owner.runner = self.schedule.wrap(NativeCpuRunner, plan, self.owner.message.emit)
            results = []
            thread = Thread(target=lambda: results.append(runner.run()), daemon=True)
            thread.start()
            deadline = time.monotonic() + 8
            rest_seen = False
            while thread.is_alive() and time.monotonic() < deadline:
                self.app.processEvents()
                rest_seen |= self.schedule.rest_until is not None
                time.sleep(0.002)
            if thread.is_alive():
                self.owner.runner_request_stop()
                thread.join(2)
            self.app.processEvents()
            self.assertFalse(thread.is_alive())
            self.assertTrue(rest_seen, self.owner.events)
            self.assertTrue(results[0].get("exhausted"), results)
            paused_at = None
            resumed = False
            for payload in self.owner.events:
                if payload.get("paused") is True:
                    paused_at = payload["active_at"]
                elif payload.get("paused") is False and paused_at is not None:
                    self.assertGreaterEqual(payload["active_at"] - paused_at, 0.10)
                    paused_at = None
                    resumed = True
            self.assertTrue(resumed)
            self.assertEqual(self.schedule.pending, "")
