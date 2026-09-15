"""保存故障后的服务恢复与预设继续调度；只使用临时合成数据。"""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .crack_service import CrackService, _CrackQueueWorker
from .hashcat_runner import HashcatPlan
from .models import CrackTarget
from .state_store import CrackStateStore
from .timeout_recovery import TimeoutRecovery


class StateRecoveryServiceTests(unittest.TestCase):
    """验证事务提交成功后才发布清理，不启动真实计算或电源动作。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.service = CrackService()
        self.addCleanup(self.service.deleteLater)
        self.service.configure_state(self.manager)
        source = self.root / "input.22000"
        source.write_bytes(b"synthetic target")
        target = CrackTarget(hash_file=str(source), source=str(source), target_id="one",
                             status="failed", selected=True, completed_preset_ids=("p1",), attempt=4)
        self.service._final_passwords["one"] = "synthetic-password"
        self.assertTrue(self.service._commit_structure(targets=(target,)))
        self.store = self.service._state_store
        self.messages = []
        self.service.messageGenerated.connect(lambda text, level: self.messages.append((text, level)))

    def fail_save(self):
        """注入两份状态都无法提交的短暂故障，保留实际文件。"""
        with patch.object(Path, "replace", side_effect=PermissionError("synthetic lock")):
            self.assertFalse(self.service._persist_targets())
        self.assertTrue(self.service._state_error)

    def primary_lock(self):
        """只占用主文件，备用路径保持真实原子写入。"""
        original = Path.replace
        def replace_file(path, target):
            if target == self.store.path:
                raise PermissionError("synthetic primary lock")
            return original(path, target)
        return patch.object(Path, "replace", replace_file)

    def test_reset_retries_after_failure_without_starting_a_job(self):
        self.fail_save()
        self.assertTrue(self.service.reset_targets(["one"]))
        self.assertFalse(self.service._state_error)
        self.assertEqual(self.service.snapshot.last_error, "")
        record = CrackStateStore(self.manager).load()[0]
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["completed_preset_ids"], ["p1"])
        self.assertEqual(record["final_password"], "synthetic-password")
        self.assertEqual(record["attempt"], 4)

    def test_clear_presets_retries_and_persists_new_attempt(self):
        self.fail_save()
        self.assertTrue(self.service.clear_preset_history(["one"]))
        self.assertFalse(self.service._state_error)
        record = CrackStateStore(self.manager).load()[0]
        self.assertEqual(record["completed_preset_ids"], [])
        self.assertEqual(record["attempt"], 5)
        self.assertEqual(record["final_password"], "synthetic-password")

    def test_clear_still_denied_rolls_back_and_reports_each_request(self):
        self.fail_save()
        previous = self.service.snapshot.targets
        count = len(self.messages)
        with patch.object(Path, "replace", side_effect=PermissionError("still locked")):
            self.assertFalse(self.service.clear_preset_history(["one"]))
            self.assertFalse(self.service.reset_targets(["one"]))
        self.assertEqual(self.service.snapshot.targets, previous)
        self.assertEqual(len(self.messages), count + 2)
        self.assertEqual(self.store.load()[0]["completed_preset_ids"], ["p1"])

    def test_recovery_commit_continues_and_deduplicates_warning(self):
        worker = SimpleNamespace(runner_request_stop=Mock())
        self.service._worker = worker
        try:
            with self.primary_lock():
                self.assertTrue(self.service._persist_targets())
                self.assertTrue(self.service._persist_targets())
            worker.runner_request_stop.assert_not_called()
            self.assertFalse(self.service._state_error)
            self.assertEqual(len(self.messages), 1)
            self.assertEqual(CrackStateStore(self.manager).load()[0]["final_password"], "synthetic-password")
        finally:
            self.service._worker = None

    def test_both_slots_fail_stops_worker_and_preserves_records(self):
        worker = SimpleNamespace(runner_request_stop=Mock())
        self.service._worker = worker
        try:
            self.fail_save()
            worker.runner_request_stop.assert_called_once()
            self.assertEqual(self.service.snapshot.task_state, "stopping")
            self.assertEqual(self.store.load()[0]["final_password"], "synthetic-password")
        finally:
            self.service._worker = None

    def test_summary_does_not_count_storage_error_as_signal_failure(self):
        self.fail_save()
        self.service._write_failures = 1
        self.service._on_queue_done({"cancelled": True, "failed": 2})
        summary = self.messages[-1][0]
        self.assertIn("本轮有 2 个信号失败", summary)
        self.assertIn("另有 1 个密码文档未导出", summary)
        self.assertIn("主、备用状态均无法保存", summary)
        self.assertFalse(self.service.is_busy)

    def test_rounds_continue_after_cpu_skip_and_primary_save_failure(self):
        first = self.service.snapshot.targets[0]
        targets = (replace(first, target_id="unsupported", completed_preset_ids=()),
                   replace(first, target_id="supported", completed_preset_ids=()))
        worker = SimpleNamespace(_indexes=[0, 1], _targets=targets, _options={},
            _mask="", _source_roots={}, _skipped_sources={}, _failed_jobs=[],
            _cracked=0, _failed=0, _cancel=Event(), message=Mock(), targetStarted=Mock(),
            targetDone=Mock(), progress=Mock())
        worker._emit_target_done = MethodType(_CrackQueueWorker._emit_target_done, worker)
        worker.runner_request_stop = worker._cancel.set
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True, session_dir=self.root / t.target_id)
                 for t in targets]
        dictionary = self.root / "words.txt"
        dictionary.write_bytes(b"synthetic-password\n")
        rounds = [(f"p{i}", f"preset-{i}", [str(dictionary)]) for i in range(3)]
        worker._options = {"selected_dictionary_presets": [r[0] for r in rounds],
            "dictionary_presets": [{"id": r[0], "dictionaries": [
                {"path": str(dictionary), "enabled": True}]} for r in rounds]}
        calls = []
        def run(_worker, plan, _runner):
            calls.append(plan.session_dir.name)
            self.assertTrue(self.service._persist_targets())
            if plan.session_dir.name == "unsupported":
                return {"error": "synthetic unsupported CPU", "unsupported_cpu": True,
                        "error_scope": "target", "retry_allowed": False}
            return {"exhausted": True}
        recovery = SimpleNamespace(run=run, continue_queue=TimeoutRecovery().continue_queue)
        self.service._worker = worker
        try:
            with self.primary_lock():
                _CrackQueueWorker._run_preset_rounds(worker, recovery, plans, rounds)
            self.assertEqual(calls, ["unsupported", "supported", "supported", "supported"])
            self.assertFalse(worker._cancel.is_set())
            self.assertEqual(worker._failed, 1)
        finally:
            self.service._worker = None


if __name__ == "__main__":
    unittest.main()
