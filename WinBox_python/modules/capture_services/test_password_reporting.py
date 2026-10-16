"""V 状态回归：模拟所有设备操作，仅在临时目录生成测试结果，Qt 离屏。"""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
from modules.capture_services.capture_service import CaptureService
from modules.capture_services.openwrt.models import AccessPointInfo, CaptureTaskType
from modules.capture_services.openwrt.password_reporting import PasswordVerificationReporter
from modules.capture_services.openwrt.password_verification import (
    OpenWrtPasswordVerifier, PasswordVerifyCancelled, PasswordVerifyUpdate,
)
from modules.capture_services.task_pause import TaskPauseControl
from modules.capture_services.privacy_mask import MASKED_TEXT
from modules.capture_services.task_worker import CaptureTaskWorker
from modules.main_pages.info_panel import InfoPanel
from modules.display_privacy import DisplayPrivacy, masker_for


class PasswordReportingTests(unittest.TestCase):
    """验证真实编排与消息槽，所有设备/等待边界均禁止执行。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.candidates = tuple(f"secret-candidate-{index:03d}" for index in range(29))
        dictionary = self.root / "dictionary.txt"
        dictionary.write_text("\n".join(self.candidates), encoding="utf-8")
        self.settings = dict(password_dictionary=str(dictionary), resolved_output_dir=str(self.root))
        self.targets = tuple(
            AccessPointInfo(f"02:00:00:00:00:{index:02X}", f"Test-network-{index}", encryption="WPA2")
            for index in range(3)
        )
        self.service = CaptureService()
        self.backend = self.service.openwrt_backend
        self.backend.ssh_client = Mock(connected=True)
        self.backend.workspace_manager = Mock()
        self.backend._finish_capture_task = Mock()
        self.verifier = self.backend.password_verifier
        self.verifier.command_runner = Mock()
        self.verifier.command_runner.run.side_effect = AssertionError("Unexpected remote operation")
        self.verifier._backup_configs = Mock()
        self.verifier._restore = Mock(return_value="")
        self.verifier._pick_radio = Mock(return_value="mock-radio")
        self.verifier._setup_environment = Mock()
        self.verifier._set_credentials = Mock()
        self.verifier._verify_connection = Mock(return_value=False)
        self.service._notify_task_result = Mock()
        self.service._maybe_auto_open_dir = Mock()
        self.backend.snapshot = replace(
            self.backend.snapshot, access_points=self.targets,
            task_type=CaptureTaskType.PASSWORD_VERIFY, task_state="capturing",
        )
        self.messages, self.failures, self.updates = [], [], []
        self.service.messageGenerated.connect(lambda text, level: self.messages.append((text, level)))
        self.privacy_owner = QWidget()
        self.privacy_owner.display_privacy = DisplayPrivacy(self.privacy_owner)
        self.privacy_owner.display_privacy.register_snapshot(self.backend.snapshot)
        self.panel = InfoPanel(self.privacy_owner, color_success_messages=True)
        self.addCleanup(self.privacy_owner.deleteLater)
        self.service.messageGenerated.connect(self.panel.append_info)
        self.addCleanup(self.panel.deleteLater)
        self.addCleanup(self.service.deleteLater)
        self.event = Event()

    def run_worker(self):
        """同步运行模拟 worker，再排空有限 Qt 队列；不启动主窗口。"""
        worker = CaptureTaskWorker(
            lambda cancel, progress, message: self.backend.verify_passwords(
                "mock-session", self.settings, self.targets, cancel, progress, message,
            ), self.event, True, True,
        )
        worker.messageChannel.connect(self.service._on_openwrt_password_message)
        worker.progressChanged.connect(self.updates.append)
        worker.progressChanged.connect(self.service._on_openwrt_password_progress)
        worker.succeeded.connect(self.service._on_openwrt_password_succeeded)
        worker.failed.connect(lambda summary, detail: self.failures.append((summary, detail)))
        worker.failed.connect(self.service._on_openwrt_password_failed)
        workspace = SimpleNamespace(local_dir=self.root / "work")
        with patch("modules.capture_services.backends.openwrt_backend.CaptureWorkspaceFactory.create", return_value=workspace):
            worker.run()
        self.app.processEvents()
        self.verifier.command_runner.run.assert_not_called()
        if self.verifier._backup_configs.called:
            self.verifier._restore.assert_called_once()
        else:
            self.verifier._restore.assert_not_called()
            self.verifier._setup_environment.assert_not_called()
        text = self.panel.info_box.toPlainText()
        for secret in self.candidates:
            self.assertNotIn(secret, text + repr(self.failures) + repr(self.updates))
        return text

    def test_found_exhausted_skipped_and_final_summary_without_duplicates(self):
        self.targets = self.targets[:2] + (replace(self.targets[2], encryption="OPN"),)
        self.verifier._verify_connection.side_effect = [True] + [False] * 29
        text = self.run_worker()
        self.assertIn("第 1/3 个：Test-network-0，开始处理", text)
        self.assertIn("第 2/3 个：Test-network-1，开始处理", text)
        self.assertIn("第 3/3 个：Test-network-2，开始处理", text)
        self.assertEqual(text.count("已找到密码，结果已写入文件"), 1)
        self.assertEqual(text.count("未找到可用密码"), 1)
        self.assertEqual(text.count("已跳过"), 1)
        self.assertIn("找到 1 个，未找到 1 个，跳过 1 个", text)
        self.assertLess(text.index("已找到密码"), text.index("第 2/3 个"))
        self.assertEqual(self.verifier._set_credentials.call_count, 30)
        self.assertEqual(self.verifier._setup_environment.call_count, 1)
        self.assertEqual(len(self.updates), 30)
        self.assertIn("当前候选的连接结果仍在核实", text)
        self.assertLessEqual(text.count("已提交"), 6)
        artifact = self.backend.snapshot.artifacts[-1]
        self.assertIn(self.candidates[0], Path(artifact.path).read_text(encoding="utf-8"))

    def test_all_actual_skip_branches(self):
        self.targets = (
            replace(self.targets[0], bssid="invalid"),
            replace(self.targets[0], ssid=""),
            replace(self.targets[0], encryption="OPN"),
            replace(self.targets[0], encryption="SAE"),
        )
        text = self.run_worker()
        self.assertEqual(text.count("已跳过"), 4)
        self.assertIn("跳过 4 个", text)
        self.verifier._set_credentials.assert_not_called()

    def test_mid_target_cancel_preserves_prior_report_and_does_not_claim_not_found(self):
        self.verifier._verify_connection.side_effect = [True, PasswordVerifyCancelled("cancel")]
        text = self.run_worker()
        self.assertIn("第 2/3 个：Test-network-1：已取消", text)
        self.assertIn("找到 1 个，未找到 0 个，跳过 0 个，取消 1 个，出错 0 个，尚未开始 1 个", text)
        self.assertNotIn("第 3/3 个", text)
        self.service._notify_task_result.assert_not_called()

    def test_multiple_dictionary_executor_uses_all_unique_candidates(self):
        first,second=self.root/"one.txt",self.root/"two.txt"
        first.write_text("\n".join(self.candidates[:15]),encoding="utf-8")
        second.write_text("\n".join(self.candidates[14:]),encoding="utf-8")
        self.settings["password_dictionaries"]=[str(first),str(second)]
        self.settings["password_dictionary"]="old-path-must-not-be-used"
        self.run_worker()
        self.assertEqual(self.verifier._set_credentials.call_count,87)
        self.assertEqual(self.updates[0].total,29)

    def test_pre_start_cancellation(self):
        self.event.set()
        text = self.run_worker()
        self.assertNotIn("开始处理", text)
        self.assertIn("尚未开始 3 个", text)

    def test_between_target_cancellation(self):
        def connected(_network, _cancel):
            self.event.set()
            return True

        self.verifier._verify_connection.side_effect = connected
        text = self.run_worker()
        self.assertIn("找到 1 个，未找到 0 个，跳过 0 个，取消 0 个，出错 0 个，尚未开始 2 个", text)
        self.assertNotIn("第 2/3 个", text)

    def test_error_after_submission_does_not_leak_remote_echo(self):
        self.verifier._verify_connection.side_effect = RuntimeError(self.candidates[0])
        text = self.run_worker()
        self.assertIn("出错，验证未完成；已提交 1 个候选", text)
        self.assertIn("出错 1 个，尚未开始 2 个", text)
        self.assertTrue(self.failures)

    def test_setup_failure_still_has_start_and_honest_error(self):
        self.verifier._pick_radio.side_effect = RuntimeError(self.candidates[0])
        text = self.run_worker()
        self.assertIn("开始处理", text)
        self.assertIn("出错，验证未完成；已提交 0 个候选", text)
        self.verifier._set_credentials.assert_not_called()

    def test_lost_connection_signature_stays_disconnected_and_redacted(self):
        self.verifier._verify_connection.side_effect = RuntimeError("Socket is closed " + self.candidates[0])
        text = self.run_worker()
        self.assertIn("SSH 连接已断开", text)
        self.assertIn("出错 1 个", text)

    def test_restore_warning_does_not_replace_found_result_or_leak_echo(self):
        self.verifier._verify_connection.return_value = True
        self.verifier._restore.return_value = self.candidates[0]
        text = self.run_worker()
        self.assertIn("找到 3 个", text)
        self.assertIn("配置恢复异常", text)

    def test_cleanup_warning_does_not_leak_echo(self):
        self.verifier._verify_connection.return_value = True
        self.backend._finish_capture_task.side_effect = RuntimeError(self.candidates[0])
        text = self.run_worker()
        self.assertIn("找到 3 个", text)
        self.assertIn("远端临时目录未清理", text)

    def test_display_masks_raw_backend_messages_and_progress(self):
        self.settings.update(mask_ssid_column=True, mask_bssid_column=True)
        self.service.set_privacy_mask(True, True)
        self.panel.set_local_masker(masker_for(value for target in self.targets for value in (target.ssid, target.bssid)))
        self.verifier._verify_connection.return_value = True
        text = self.run_worker()
        self.assertIn(MASKED_TEXT, text)
        for target in self.targets:
            self.assertNotIn(target.ssid, text)
            self.assertNotIn(target.bssid, text)
        self.assertIn(self.targets[0].ssid, repr(self.panel.export_entries()))
        self.panel.set_local_masker(None)
        self.assertIn(self.targets[0].ssid, self.panel.info_box.toPlainText())
        self.assertIn(self.targets[0].ssid, self.updates[0].target_label)

    def test_independent_masks_and_live_queued_message(self):
        for ssid_mask in (False, True):
            for bssid_mask in (False, True):
                for ssid in ("Network-label", ""):
                    target = replace(self.targets[0], ssid=ssid)
                    settings = dict(mask_ssid_column=ssid_mask, mask_bssid_column=bssid_mask)
                    messages = []
                    reporter = PasswordVerificationReporter((target,), settings, lambda t, l: messages.append(t), None)
                    reporter.target_event(0)
                    value = ssid or target.bssid
                    masked = ssid_mask if ssid else bssid_mask
                    self.assertIn(value, messages[0])
                    values = ([target.ssid] if ssid_mask else []) + ([target.bssid] if bssid_mask else [])
                    projected = masker_for(values, mask_mac=bssid_mask).text(messages[0])
                    self.assertIn(MASKED_TEXT if masked else value, projected)
                    if masked:
                        self.assertNotIn(value, projected)
        worker = CaptureTaskWorker(lambda _: None, self.event)
        worker.messageChannel.connect(self.service._on_openwrt_password_message, Qt.QueuedConnection)
        worker.messageChannel.emit(f"{self.targets[0].ssid} {self.targets[0].bssid}", "info")
        self.privacy_owner.display_privacy.set_enabled(True)
        self.app.processEvents()
        self.assertIn(self.targets[0].ssid, self.messages[-1][0])
        self.assertIn(self.targets[0].bssid, self.messages[-1][0])
        self.assertNotIn(self.targets[0].ssid, self.panel.info_box.toPlainText())
        self.assertNotIn(self.targets[0].bssid, self.panel.info_box.toPlainText())
        self.privacy_owner.display_privacy.set_enabled(False)
        self.assertIn(self.targets[0].ssid, self.panel.info_box.toPlainText())

    def test_progress_is_bounded_at_dictionary_limit(self):
        messages, updates = [], []
        reporter = PasswordVerificationReporter(self.targets, {}, lambda t, l: messages.append(t), updates.append)
        reporter.target_event(0)
        for tried in range(1, 100001):
            reporter.progress(PasswordVerifyUpdate(tried, 100000, target_total=3))
        self.assertLessEqual(len(messages), 13)
        self.assertEqual(len(updates), 100000)
        self.assertIn("100000/100000", messages[-1])


class PasswordPauseTxtTests(unittest.TestCase):
    """V 暂停/停止/TXT：只用内存事件与本地文件，不连设备。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.event = Event()
        self.verifier = OpenWrtPasswordVerifier(Mock())
        self.verifier._backup_configs = Mock()
        self.verifier._restore = Mock(return_value="")
        self.verifier._pick_radio = Mock(return_value="mock-radio")
        self.verifier._setup_environment = Mock()
        self.verifier._set_credentials = Mock()

    def test_pause_blocks_at_next_candidate_boundary_then_resumes(self):
        target = AccessPointInfo("02:00:00:00:00:AA", "PauseNet", encryption="WPA2")
        seen = []

        def connected(_network, _cancel):
            seen.append(1)
            if len(seen) == 1:
                control.set_paused(True)
            return len(seen) >= 3

        self.verifier._verify_connection = Mock(side_effect=connected)
        control = TaskPauseControl(self.event, Mock())
        result_box = {}

        def run():
            result_box["results"] = self.verifier.verify_targets(
                (target,), tuple(f"secret-candidate-{index:03d}" for index in range(5)),
                "session1", self.root, self.event, None, None, pause_control=control,
            )

        import threading
        worker = threading.Thread(target=run)
        worker.start()
        worker.join(timeout=10)
        # 首候选完成后暂停请求已消费，继续后应从下一候选开始并最终成功。
        self.assertTrue(worker.is_alive())
        self.assertEqual(control.state, "paused")
        self.assertTrue(control.set_paused(False))
        worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        entry = result_box["results"][0]
        self.assertTrue(entry.found)
        self.assertEqual(entry.tried, 3)
        self.verifier._restore.assert_called_once()

    def test_stop_while_paused_wakes_and_runs_restore(self):
        target = AccessPointInfo("02:00:00:00:00:BB", "StopNet", encryption="WPA2")
        started = Event()

        def connected(_network, _cancel):
            import time
            started.set()
            time.sleep(0.5)
            return False

        self.verifier._verify_connection = Mock(side_effect=connected)
        control = TaskPauseControl(self.event, Mock())
        outcome = {}

        def run():
            try:
                self.verifier.verify_targets(
                    (target,), tuple(f"secret-candidate-{index:03d}" for index in range(4)),
                    "session2", self.root, self.event, None, None, pause_control=control,
                )
            except PasswordVerifyCancelled as exc:
                outcome["cancelled"] = str(exc)

        import threading
        worker = threading.Thread(target=run)
        worker.start()
        self.assertTrue(started.wait(timeout=10))
        self.assertTrue(control.set_paused(True))
        deadline = 10.0
        import time as _time
        end = _time.monotonic() + deadline
        while control.state != "paused" and _time.monotonic() < end:
            _time.sleep(0.05)
        self.assertEqual(control.state, "paused")
        control.cancel()
        worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertIn("cancelled", outcome)
        self.verifier._restore.assert_called_once()

    def test_txt_header_exact_and_data_has_no_raw_tabs_or_newlines(self):
        target = AccessPointInfo("02:00:00:00:00:CC", "Tab\tName\nX", encryption="WPA2")
        tricky = "pass\tword\n123"
        self.verifier._verify_connection = Mock(return_value=True)
        outcome = self.verifier._verify_single(
            target, (tricky,), 0, 1, "wifinet_pwx", "pwnet_x",
            self.root, None, None, True, pause_control=None,
        )
        path = Path(outcome["entry"].password_file)
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "Wi-Fi名称\tMAC\t密码")
        self.assertEqual(len(lines), 2)
        for field in lines[1].split("\t"):
            self.assertNotIn("\t", field)
            self.assertNotIn("\n", field)
            self.assertNotIn("\r", field)
        self.assertEqual(len(lines[1].split("\t")), 3)


if __name__ == "__main__":
    unittest.main()
