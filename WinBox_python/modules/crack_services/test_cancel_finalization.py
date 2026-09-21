"""取消收尾回归：合成计划与假执行器，不运行真实计算。"""
import unittest
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from .crack_service import CrackService, _CrackQueueWorker
from .hashcat_runner import HashcatPlan
from .models import CrackProgress
from .test_crack_queue import CrackQueueFixture
from .test_preset_sequential import PresetSequentialTests, target
from .timeout_recovery import TimeoutRecovery
from PySide6.QtCore import QEventLoop, QTimer


class RoundCancellationTests(unittest.TestCase):
    """取消停止调度，但所有已开始目标仍完整且仅收尾一次。"""
    setUp = PresetSequentialTests.setUp
    worker = PresetSequentialTests.worker

    def exercise(self, cancel_at, result=None, event_only=False):
        fake = self.worker(tuple(target(f"t{i}", f"LongSsid{i}") for i in range(3)))
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True,
                            dictionaries=tuple(self.dicts.values()),
                            session_dir=self.root / t.target_id) for t in fake._targets]
        calls = []
        def run(worker, plan, runner):
            calls.append(plan.hash_file)
            if len(calls) == cancel_at:
                worker._cancel.set()
                return dict(result or {}, worked=True, **({} if event_only else {"cancelled": True}))
            return {"exhausted": True, "worked": True}
        recovery = SimpleNamespace(run=run, continue_queue=TimeoutRecovery().continue_queue)
        _CrackQueueWorker._run_preset_rounds(fake, recovery, plans, self.rounds)
        started = {c.args[0] for c in fake.targetStarted.emit.call_args_list}
        done = [c.args[0] for c in fake.targetDone.emit.call_args_list]
        self.assertEqual(len(calls), cancel_at)
        self.assertEqual({b["target_id"] for b in done}, started)
        self.assertEqual(len(done), len(started))
        self.assertEqual(fake._round_emitted, started)
        return fake, done

    def test_cancel_each_target_and_round_finalizes_all_started(self):
        for event_only in (False, True):
            for cancel_at in range(1, 7):
                with self.subTest(event_only=event_only, cancel_at=cancel_at):
                    self.exercise(cancel_at, event_only=event_only)

    def test_cancel_preserves_confirmed_hit(self):
        fake, done = self.exercise(2, {"cracked": True, "password": "synthetic-password"})
        current = next(b for b in done if b["target_id"] == "t1")
        self.assertTrue(current["cracked"])
        self.assertEqual(current["password"], "synthetic-password")
        self.assertEqual(fake._cracked, 1)

    def test_cancel_preserves_cleanup_error_and_worked(self):
        fake, done = self.exercise(2, {"error": "synthetic cleanup failure", "retry_allowed": False})
        current = next(b for b in done if b["target_id"] == "t1")
        self.assertEqual(current["error"], "synthetic cleanup failure")
        self.assertTrue(current["worked"])
        self.assertEqual(fake._failed, 1)


class ServiceCancellationTests(CrackQueueFixture):
    def setUp(self):
        super().setUp()
        second = self.root / "second.txt"
        patch("modules.crack_services.dictionary_availability.preflight_sources", return_value={
            "paths": (str(self.root / "dict.txt"), str(second)),
            "roots": {str(self.root / "dict.txt"): (str(self.root / "dict.txt"),),
                      str(second): (str(second),)},
            "failures": {}}).start()

    def test_previous_failure_is_not_reported_as_stop_failure(self):
        """先前信号失败后正常取消，明确汇总历史原因而非误报取消故障。"""
        self.two_targets()
        first, second = self.service.snapshot.targets
        self.service.snapshot = replace(self.service.snapshot, task_state="stopping", targets=(
            replace(first, status="failed", note="synthetic earlier failure"),
            replace(second, status="running", processed=True)))
        self.service._worker = SimpleNamespace(_targets=(first, second), _cancel=Event(),
            _password_result_taken=False, deleteLater=Mock(), runner_request_stop=Mock())
        messages = []
        self.service.messageGenerated.connect(lambda text, level: messages.append((text, level)))
        self.service._on_queue_done({"cancelled": True, "failed": 1})
        self.assertEqual(self.service.snapshot.targets[1].status, "interrupted")
        self.assertTrue(self.service.snapshot.targets[1].selected)
        self.assertIn("跑包已停止", messages[-1][0])
        self.assertIn("本轮有 1 个信号失败", messages[-1][0])
        self.assertIn("synthetic earlier failure", messages[-1][0])
        self.assertNotIn("停止期间发生错误", messages[-1][0])
        self.assertFalse(self.service.is_busy)

    """真实服务取消、重新开始、手动清理及持久化回放。"""

    def finish(self):
        """在同一有界期限内等待队列及其终局发起的维护，不能提前析构线程。"""
        loop = QEventLoop()
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        self.service.activityChanged.connect(loop.quit)
        deadline.start(4000)
        try:
            while self.service.is_busy and deadline.isActive():
                loop.exec()
        finally:
            self.service.activityChanged.disconnect(loop.quit)
            deadline.stop()
        self.assertFalse(self.service.is_busy)
        self.assertIsNone(self.service._worker)

    def test_cancel_second_target_then_restart_without_reselection(self):
        self.two_targets()
        second_dict = self.root / "second.txt"
        second_dict.write_bytes(b"synthetic-password\n")
        self.options.update(try_ssid_password=False, preset_sequential=True,
            selected_dictionary_presets=["p1", "p2"], dictionary_presets=[
                {"id": "p1", "name": "first", "dictionaries": self.options["dictionaries"]},
                {"id": "p2", "name": "second", "dictionaries": [
                    {"path": str(second_dict), "enabled": True}]}])
        initial_ids = [t.target_id for t in self.service.snapshot.targets]
        self.service._state_store = SimpleNamespace(save=Mock())
        snapshots, calls = [], []
        self.service.snapshotChanged.connect(lambda snapshot: snapshots.append(snapshot))
        def run(worker, plan, runner):
            calls.append(plan.hash_file)
            worker.progress.emit({"phase_id": "dictionary:compute", "current": 1, "total": 10, "worked": True})
            if len(calls) == 2:
                if not worker._cancel.wait(2):
                    raise AssertionError("main-thread cancellation not received")
                return {"cancelled": True, "worked": True}
            return {"exhausted": True, "worked": True}
        def stop_current(snapshot):
            if (snapshot.task_state == "running" and snapshot.current_index == 1
                    and snapshot.targets[1].processed):
                self.service.stop_async()
        self.service.snapshotChanged.connect(stop_current)
        with patch.object(TimeoutRecovery, "run", side_effect=run):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.service.snapshotChanged.disconnect(stop_current)
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["interrupted", "interrupted"])
        self.assertTrue(all(t.selected for t in self.service.snapshot.targets))
        self.assertEqual(self.service.snapshot.current_index, -1)
        self.assertTrue(all(t.status not in {"running", "waiting", "paused"}
            for s in snapshots if s.task_state == "idle" for t in s.targets))
        self.service._run_after_action.assert_not_called()
        saved = self.service._state_store.save.call_args.args[0]
        self.assertTrue(all(r["selected"] for r in saved))
        restored = CrackService()
        self.addCleanup(restored.deleteLater)
        restored.set_saved_targets(saved)
        self.assertEqual([t.target_id for t in restored.snapshot.targets], initial_ids)
        self.assertTrue(all(t.selected for t in restored.snapshot.targets))
        calls.clear()
        with patch.object(TimeoutRecovery, "run", side_effect=lambda w, p, r:
                          calls.append(p.hash_file) or {"exhausted": True, "worked": True}):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(len(calls), 4)
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["exhausted", "exhausted"])

    def test_idle_reset_repairs_running_but_preserves_history_and_results(self):
        current = replace(self.service.snapshot.targets[0], status="running", processed=True,
            result_file="synthetic-result.txt", completed_preset_ids=("p1",), attempt=3)
        self.service.snapshot = replace(self.service.snapshot, targets=(current,))
        self.assertTrue(self.service.reset_targets([current.target_id]))
        self.assertEqual(self.service.snapshot.targets[0], replace(current, status="pending", note="待跑。"))

    def test_reset_does_not_touch_live_worker(self):
        current = replace(self.service.snapshot.targets[0], status="running")
        self.service.snapshot = replace(self.service.snapshot, targets=(current,))
        self.service._worker = SimpleNamespace()
        try:
            self.service.reset_targets([current.target_id])
            self.assertIs(self.service.snapshot.targets[0], current)
        finally:
            self.service._worker = None

    def test_queue_terminal_reconciles_owned_transients_before_idle(self):
        self.two_targets()
        owned = tuple(replace(t, status=status, processed=True,
            progress=CrackProgress(current=2, total=10))
            for t, status in zip(self.service.snapshot.targets, ("waiting", "running")))
        self.service.snapshot = replace(self.service.snapshot, targets=owned, task_state="stopping", current_index=1)
        self.service._worker = SimpleNamespace(_targets=owned, _cancel=Event(),
            _password_result_taken=False, deleteLater=Mock(), runner_request_stop=Mock())
        self.service._state_store = SimpleNamespace(save=Mock())
        self.service._on_queue_done({"cancelled": True})
        self.assertEqual(self.service.snapshot.task_state, "idle")
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["interrupted", "interrupted"])
        self.assertTrue(all(t.selected and t.progress.current == 2 for t in self.service.snapshot.targets))
        self.assertTrue(all(not t.progress.indeterminate for t in self.service.snapshot.targets))
        self.assertIsNone(self.service._worker)
        self.assertEqual(self.service.snapshot.current_index, -1)
