"""取消与跨启动续跑回归；fake 引擎按安全恢复点提交，不接受 GUI 进度。"""

import io
import json
import os
from dataclasses import replace
from pathlib import Path
from subprocess import Popen as _REAL_POPEN
from unittest.mock import Mock, patch

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .crack_service import CrackService, _CrackQueueWorker
from .test_crack_queue import CrackQueueFixture, FakeProcess, FakeOutput


class CollateralProcess:
    """行为端正的杂散进程替身（备用：直通真实短命令失败时才用，不记入进程表）。

    首选永远是真实短命令；本替身只在真实执行失败时兜底，避免标准库调用崩溃。
    """

    def __init__(self, args=None):
        self.args = args
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO()
        self.stderr = io.BytesIO()
        self.returncode = 0
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def communicate(self, input=None, timeout=None):  # noqa: A002 - 与 Popen 同签名
        return b"", b""

    def kill(self):
        self.killed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _is_hashcat_probe(args):
    """版本/设备探针不算真正的跑包进程。"""

    if not isinstance(args, (list, tuple)):
        return False
    return "--version" in args or "-I" in args


def _is_real_hashcat_run(args):
    """真正的跑包进程：fake.exe 发起且不是版本/设备探针。"""

    if not isinstance(args, (list, tuple)) or not args:
        return False
    return str(args[0]).lower().endswith("fake.exe") and not _is_hashcat_probe(args)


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
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["interrupted", "pending"])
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
        self.assertEqual(self.service.snapshot.targets[0].status, "interrupted")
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

    def test_late_exhaustion_after_cancel_stays_interrupted_and_no_actions(self):
        original = self.service._on_target_done
        def late(payload):
            self.service.stop_async()
            original(payload)
        self.service._on_target_done = late
        notice = Mock()
        self.service.taskFinishedNotice.connect(notice)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "interrupted")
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
        base_spawn = self.popen.side_effect

        def spawn(args, **kwargs):
            # hashcat 本体走假进程并记入进程表；标准库/系统顺手起的短命令走真实
            # 执行（瞬间结束、调用方自回收），不记入进程表、不干扰收尾断言。
            if isinstance(args, (list, tuple)) and args \
                    and str(args[0]).lower().endswith("fake.exe"):
                return base_spawn(args, **kwargs)
            try:
                return _REAL_POPEN(args, **kwargs)
            except OSError:
                return CollateralProcess(args)

        self.popen.side_effect = spawn

        def maybe_stop(snapshot):
            runs = [args for args in self.args if _is_real_hashcat_run(args)]
            if snapshot.task_state == "running" and runs:
                self.service.stop_async()

        self.service.snapshotChanged.connect(maybe_stop)
        # 预检与设备探针只负责前置可读性，不是本用例的被测对象；双双秒过，
        # 队列直达真跑包，stop 精确落在活的 hashcat 进程上，不依赖任何耗时。
        from .test_gpu_backend import device_text
        clean_report = {"paths": (str(self.root / "dict.txt"),), "failures": {}, "roots": {}}

        def fake_capture(exe, args, cancel_event=None, timeout=None):
            if list(args or [])[:1] == ["--version"]:
                return 0, "v7.1.2"
            return 0, device_text()

        with patch("modules.crack_services.dictionary_availability.preflight_sources",
                   return_value=clean_report), \
                patch("modules.crack_services.device_probe._run_capture",
                      side_effect=fake_capture):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        # 杀必须真实落到跑包进程身上（而不是开始前就停导致无进程可杀的空心通过）。
        self.assertTrue(any(getattr(proc, "killed", False) for proc in self.processes))
        self.assertEqual(self.service.snapshot.targets[0].status, "pending")
        self.assertFalse(list(self.root.rglob("*.exhausted")))
        self.assertFalse(list(self.root.rglob("*.restore")))
        self.service._run_after_action.assert_not_called()

    def test_changed_source_and_policy_keep_completed_dictionary(self):
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        old_marker = next(self.root.rglob("*.exhausted"))
        self.service.snapshot = replace(self.service.snapshot, targets=(replace(
            self.service.snapshot.targets[0], status="pending"),))
        (self.root / "dict.txt").write_bytes(b"new dictionary version\n")
        self.options.update(workload=1, gpu_device="3")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertNotIn("--restore", self.args[-1])
        self.assertTrue(old_marker.exists())

    def test_gpu_cancel_edit_resume_uses_stable_target_dictionary_records(self):
        self.cancel_edit_resume("gpu")

    def test_cpu_cancel_edit_resume_uses_stable_target_dictionary_records(self):
        self.cancel_edit_resume("cpu")

    def cancel_edit_resume(self, mode):
        """真实队列取消第二本两次，期间禁用、移除、重排、添加及重新启用第一本。"""
        from .test_native_cpu import fixture
        from .native_cpu_runner import NativeCpuRunner, verify_candidate
        from .hashcat_runner import HashcatRunner
        self.two_targets()
        for target in self.service.snapshot.targets:
            Path(target.hash_file).write_text(fixture(), encoding="ascii")
        paths = [self.root / name for name in ("dict.txt", "b.txt", "c.txt", "d.txt")]
        for index, path in enumerate(paths):
            path.write_bytes((f"wrong-{index:03d}\n" * (12 if index == 1 else 1)).encode())
        self.options.update(compute_mode=mode, cpu_threads=1)
        first_id, second_id = [t.target_id for t in self.service.snapshot.targets]
        self.service.set_target_selected(second_id, False)
        self.options["dictionaries"] = [{"path": str(p), "enabled": True} for p in paths[:2]]
        stop = [True]
        stop_offset = [40]
        started, verified = [], []
        runner_type = NativeCpuRunner if mode == "cpu" else HashcatRunner
        original_init = runner_type.__init__

        def initialize(runner, plan, progress, message):
            def report(payload):
                progress(payload)
                if (stop[0] and payload.get("current", 0) >= (stop_offset[0] if mode == "cpu" else 1)
                        and Path(plan.dictionaries[payload["job_index"] - 1]) == paths[1]):
                    runner.request_stop()
            original_init(runner, plan, report, message)

        def spawn(args, **kwargs):
            restore = Path(args[args.index("--restore-file-path") + 1])
            dictionary = json.loads(restore.read_text())["dictionary"] if "--restore" in args else args[-1]
            started.append(Path(dictionary).name)
            process = CheckpointProcess(restore, dictionary) if stop[0] and Path(dictionary) == paths[1] else FakeProcess()
            self.args.append(args)
            self.processes.append(process)
            return process

        def verify(password, records):
            verified.append(password)
            return verify_candidate(password, records)

        self.popen.side_effect = spawn
        with patch.object(runner_type, "__init__", initialize), patch(
                "modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            self.assertEqual(self.service.snapshot.targets[0].status, "interrupted")
            markers = set(self.root.rglob("dictionary-*.exhausted"))
            self.assertEqual(len(markers), 1)
            group = self.service.add_group("resume")
            self.assertTrue(self.service.move_targets((first_id,), group))
            self.options["dictionaries"] = [
                {"path": str(paths[2]), "enabled": True},
                {"path": str(paths[1]), "enabled": True},
                {"path": str(paths[0]), "enabled": False}]
            self.options.update(workload=1, cpu_threads=1)
            stop_offset[0] = 80
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            self.assertTrue(all(p.exists() for p in markers))
            # 移除再加回同路径，并改变元数据；完成事实不失效。
            self.options["dictionaries"].pop()
            stamp = paths[0].stat()
            os.utime(paths[0], ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1000000000))
            self.options["dictionaries"] = [{"path": str(p), "enabled": True}
                                           for p in (paths[0], paths[3], paths[1], paths[2])]
            stop[0] = False
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
            if mode == "gpu":
                self.assertEqual(started, ["dict.txt", "b.txt", "c.txt", "b.txt", "d.txt", "b.txt"])
            else:
                self.assertEqual(verified, [b"wrong-000"] + [b"wrong-001"] * 4 + [b"wrong-002"]
                                 + [b"wrong-001"] * 4 + [b"wrong-003"] + [b"wrong-001"] * 4)
            started.clear()
            verified.clear()
            self.assertTrue(self.service.start_async(self.options, target_ids=(second_id,)))
            self.finish()
            if mode == "gpu":
                self.assertEqual(started, ["dict.txt", "d.txt", "b.txt", "c.txt"])
            else:
                self.assertEqual(verified, [b"wrong-000", b"wrong-003"] + [b"wrong-001"] * 12 + [b"wrong-002"])
            self.assertEqual({t.status for t in self.service.snapshot.targets}, {"exhausted"})
            self.service.reset_targets((first_id,))
            self.assertEqual(next(t.attempt for t in self.service.snapshot.targets if t.target_id == first_id), 1)
            started.clear()
            verified.clear()
            self.assertTrue(self.service.start_async(self.options, target_ids=(first_id,)))
            self.finish()
            self.assertEqual(len(started) if mode == "gpu" else len(verified), 4 if mode == "gpu" else 15)

    def test_archive_cache_version_keeps_completed_member_cpu_and_gpu(self):
        """缓存版本变化仍按来源包及成员跳过；同名普通字典保持独立。"""
        import zipfile
        from .test_native_cpu import fixture
        from .native_cpu_runner import NativeCpuRunner, verify_candidate
        from .hashcat_runner import HashcatRunner
        (self.root / "input.22000").write_text(fixture(), encoding="ascii")
        archive = self.root / "words.zip"
        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("nested/a.txt", b"archive-first\n")
            stream.writestr("nested/b.txt", b"archive-second\n" * 8)
        plain = self.root / "a.txt"
        plain.write_bytes(b"plain-independent\n")
        for mode in ("cpu", "gpu"):
            with self.subTest(mode=mode):
                target = self.service.snapshot.targets[0]
                self.service.snapshot = replace(self.service.snapshot, targets=(replace(
                    target, status="pending", attempt=target.attempt + 1),))
                self.options.update(compute_mode=mode, cpu_threads=1,
                    dictionaries=[{"path": str(archive), "enabled": True}])
                runner_type = NativeCpuRunner if mode == "cpu" else HashcatRunner
                original = runner_type.__init__
                def initialize(runner, plan, progress, message):
                    def report(payload):
                        progress(payload)
                        if "b.txt" in payload.get("title", "") and payload.get("current", 0) > 0:
                            runner.request_stop()
                    original(runner, plan, report, message)
                with patch.object(runner_type, "__init__", initialize):
                    self.assertTrue(self.service.start_async(self.options))
                    self.finish()
                self.assertEqual(self.service.snapshot.targets[0].status, "interrupted")
                stamp = archive.stat()
                os.utime(archive, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1000000000))
                self.options["dictionaries"].append({"path": str(plain), "enabled": True})
                before = len(self.args)
                with patch("modules.crack_services.native_cpu_runner.verify_candidate", wraps=verify_candidate) as verified:
                    self.assertTrue(self.service.start_async(self.options))
                    self.finish()
                self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")
                if mode == "gpu":
                    self.assertEqual([Path(args[-1]).name for args in self.args[before:]], ["b.txt", "a.txt"])
                    self.assertTrue(all("--restore" not in args for args in self.args[before:]))
                else:
                    self.assertEqual([c.args[0] for c in verified.call_args_list],
                                     [b"archive-second"] * 8 + [b"plain-independent"])

    def test_changed_partial_dictionary_does_not_restore_old_gpu_offset(self):
        self.popen.side_effect = lambda args, **kwargs: self._partial_spawn(args)
        def cancel(snapshot):
            if snapshot.task_state == "running" and snapshot.progress.current == 9:
                self.service.stop_async()
        self.service.snapshotChanged.connect(cancel)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        restore = next(self.root.rglob("*.restore"))
        self.assertFalse(list(self.root.rglob("*.exhausted")))
        self.service.snapshotChanged.disconnect(cancel)
        (self.root / "dict.txt").write_bytes(b"changed partial dictionary\n")
        self.popen.side_effect = self.spawn
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertNotIn("--restore", self.args[-1])
        self.assertTrue(restore.exists())

    def _partial_spawn(self, args):
        restore = Path(args[args.index("--restore-file-path") + 1])
        process = CheckpointProcess(restore, args[-1])
        self.args.append(args)
        self.processes.append(process)
        return process

    def test_explicit_retry_of_finished_target_has_persistent_new_attempt(self):
        self.service.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.service.reset_targets((self.service.snapshot.targets[0].target_id,))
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
