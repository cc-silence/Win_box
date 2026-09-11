"""取消与跨启动续跑回归；fake 引擎按安全恢复点提交，不接受 GUI 进度。"""

import io
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .crack_service import CrackService, _CrackQueueWorker
from .test_crack_queue import CrackQueueFixture, FakeProcess, FakeOutput


class CheckpointProcess(FakeProcess):
    """模拟 q 收尾写安全点，c 仅切换下次更新退出，强杀不创建恢复文件。"""

    def __init__(self, restore, dictionary):
        super().__init__(hold=True)
        self.keys = []
        self.checkpoint_enabled = False
        process = self

        class Input(io.BytesIO):
            def write(self, raw):
                process.keys.append(raw)
                if raw == b"c":
                    process.checkpoint_enabled = not process.checkpoint_enabled
                if raw == b"q":
                    # 正常退出收尾调用 cycle_restore，无需先等默认 60 秒周期。
                    restore.write_text(json.dumps({"word": 4, "dictionary": dictionary}), encoding="utf-8")
                    process.returncode = 2
                    process.ended.set()
                return super().write(raw)

        class Output(FakeOutput):
            first = True

            def read1(self, size):
                if self.first:
                    self.first = False
                    return b"Status...........: Running\nProgress.........: 9/100\n\n"
                return super().read1(size)

        self.stdin = Input()
        self.stdout = Output(self.ended)


class CrackResumeTests(CrackQueueFixture):
    """在真实 worker、服务槽与持久状态之间验证恢复身份和取消边界。"""

    def test_cancel_restart_skips_exhausted_dictionary_and_restores_engine_offset(self):
        self.two_targets()
        later = self.root / "later.txt"
        later.write_bytes(b"synthetic dictionary\n")
        self.options["dictionaries"].append({"path": str(later), "enabled": True})
        manager = CaptureSettingsManager(self.root / "settings.json")
        self.service.configure_state(manager)
        restored = []

        def spawn(args, **kwargs):
            self.args.append(args)
            restore = Path(args[args.index("--restore-file-path") + 1])
            if "--restore" in args:
                restored.append(json.loads(restore.read_text(encoding="utf-8")))
                restore.unlink()  # 引擎在自然穷尽时移除自己的恢复文件。
                process = FakeProcess()
            elif args[-1] == str(later) and not restored:
                process = CheckpointProcess(restore, args[-1])
            else:
                process = FakeProcess()
            self.processes.append(process)
            return process

        self.popen.side_effect = spawn
        def cancel(snapshot):
            if snapshot.task_state == "running" and snapshot.progress.current == 9:
                self.service.stop_async()
        self.service.snapshotChanged.connect(cancel)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["pending", "pending"])
        self.assertEqual(self.processes[-1].keys, [b"q"])
        self.assertFalse(self.processes[-1].killed)
        self.assertEqual(len(self.args), 2)
        self.service._run_after_action.assert_not_called()
        self.assertEqual(self.service.snapshot.targets[0].progress.current, 9)

        old = self.service
        self.service = CrackService()
        self.service.work_dir = lambda: self.root
        self.service._run_after_action = Mock()
        self.service.snapshotChanged.connect(self.record)
        self.service.configure_state(manager)
        old.deleteLater()
        self.assertEqual(self.service._state_store.path, manager.path.with_suffix(".crack-state.json"))
        self.assertEqual(self.service.snapshot.targets[0].status, "pending")
        self.assertEqual(self.service.snapshot.targets[0].progress.current, 9)
        manager.save({"crack": dict(self.options, targets=[])})
        self.assertEqual(len(self.service._state_store.load()), 2)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(restored, [{"word": 4, "dictionary": str(later)}])
        self.assertIn("--restore", self.args[2])
        self.assertEqual(len(self.args), 5)  # 首目标只续跑第二本；第二个目标跑完整两本。
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["exhausted", "exhausted"])
        self.service._run_after_action.assert_called_once()

    def test_cancel_before_runner_preserves_existing_checkpoint(self):
        checkpoint = self.root / "existing.restore"
        checkpoint.write_bytes(b"engine-owned")
        original = _CrackQueueWorker._build_plan
        def cancel(worker, target, index):
            plan = original(worker, target, index)
            worker.runner_request_stop()
            return plan
        with patch.object(_CrackQueueWorker, "_build_plan", cancel):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(checkpoint.read_bytes(), b"engine-owned")
        self.assertEqual(self.service.snapshot.targets[0].status, "pending")
        self.popen.assert_not_called()
        self.service._run_after_action.assert_not_called()

    def test_late_exhaustion_after_cancel_stays_pending_and_no_actions(self):
        original = self.service._on_target_done
        def late(payload):
            self.service.stop_async()
            original(payload)
        self.service._on_target_done = late
        notice = Mock()
        self.service.taskFinishedNotice.connect(notice)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "pending")
        notice.assert_not_called()
        self.service._run_after_action.assert_not_called()
        self.service._on_target_done = original
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")

    def test_late_verified_password_is_saved_without_cancel_actions(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="stopping")
        self.service._last_options = dict(self.options, output_dir=str(self.root))
        found, opened, messages = Mock(), Mock(), []
        self.service.passwordFound.connect(found)
        self.service.resultDirectoryRequested.connect(opened)
        self.service.messageGenerated.connect(lambda text, level: messages.append(level))
        self.service._on_target_done({"index": 0, "cracked": True, "password": "verified-password"})
        self.assertTrue(Path(self.service.snapshot.targets[0].result_file).is_file())
        found.assert_not_called()
        opened.assert_not_called()
        self.assertNotIn("success", messages)
        self.assertFalse(self.service._found_passwords)

    def test_force_kill_with_exit_one_never_marks_dictionary_exhausted(self):
        class KilledWithOne(FakeProcess):
            def kill(self):
                super().kill()
                self.returncode = 1
        self.factory = lambda: KilledWithOne(hold=True)
        self.service.snapshotChanged.connect(lambda snapshot:
            self.service.stop_async() if snapshot.task_state == "running" else None)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "pending")
        self.assertFalse(list(self.root.rglob("*.exhausted")))
        self.assertFalse(list(self.root.rglob("*.restore")))
        self.service._run_after_action.assert_not_called()

    def test_changed_source_invalidates_completed_dictionary(self):
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        old_marker = next(self.root.rglob("*.exhausted"))
        self.service.snapshot = replace(self.service.snapshot, targets=(replace(
            self.service.snapshot.targets[0], status="pending"),))
        (self.root / "dict.txt").write_bytes(b"new dictionary version\n")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2)
        self.assertNotIn("--restore", self.args[-1])
        self.assertTrue(old_marker.exists())

    def test_explicit_retry_of_finished_target_has_persistent_new_attempt(self):
        self.service.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.service.reset_targets((0,))
        self.assertEqual(self.service.snapshot.targets[0].attempt, 1)
        self.assertEqual(self.service._state_store.load()[0]["attempt"], 1)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2)
        self.assertNotEqual(self.args[0][2], self.args[1][2])

    def test_fragmented_console_sequences_do_not_corrupt_progress(self):
        from .output_protocol import HashcatOutputProtocol
        lines = []
        protocol = HashcatOutputProtocol(lines.append, lambda *_: None)
        for chunk in (b"\x1b[", b"32mStatus...........: Running\x1b[0", b"m\r\n",
                      b"\x1b]0;test", b"\x07Progress.........: 9/100\r\n"):
            protocol.feed(chunk)
        protocol.finish()
        self.assertIn("Status...........: Running", lines)
        self.assertIn("Progress.........: 9/100", lines)
        self.assertNotIn("\x1b", "".join(lines))
