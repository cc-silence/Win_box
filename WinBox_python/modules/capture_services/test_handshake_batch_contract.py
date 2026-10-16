"""批次结果契约回归；远端与文件产物边界使用 mock。"""

import os
import unittest
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from modules.capture_services.backends.openwrt_backend import (
    CaptureCleanupError, HandshakeBatchResult, HandshakeTargetResult, OpenWrtCaptureBackend,
)
from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult
from modules.capture_services.openwrt.models import OpenWrtConnectionState, OpenWrtSessionSnapshot
from modules.capture_services.openwrt.radio_policy import IdleRadioUnavailable
from modules.capture_services.test_auto_handshake import point

BACKEND = "modules.capture_services.backends.openwrt_backend"


def saved(index=1, verdict="m1m2", path="saved.cap"):
    """构造已落地结果的结构化回传。"""
    target = point(index)
    return HandshakeTargetResult(target, HandshakeCaptureResult(path, target.bssid, target.ssid, verdict, "fixture result"))


class BatchContractTests(unittest.TestCase):
    def setUp(self):
        self.backend = OpenWrtCaptureBackend()
        self.backend.ssh_client = SimpleNamespace(connected=True)
        self.backend.workspace_manager = Mock()
        self.backend._finish_capture_task = Mock()
        self.backend._capture_single_handshake = Mock(return_value=(saved(), False))
        self.event = Event()
        self.options = {"resolved_output_dir": "fixture-output", "handshake_rounds": 1}
        for name in ("Path.mkdir", "local_session_root", "CaptureWorkspaceFactory.create"):
            patcher = patch(BACKEND + "." + name)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_batch(self, targets=None, **kwargs):
        return self.backend.capture_handshakes_passive("fixture", self.options,
            targets or (point(), point(2)), self.event, **kwargs)

    def test_cleanup_failure_preserves_result_and_publishes_before_cleanup(self):
        order = []
        self.backend._finish_capture_task.side_effect = lambda *args: (
            order.append("cleanup"), (_ for _ in ()).throw(CaptureCleanupError("cleanup failed", ("monitor", "directory"))),
        )
        result = self.run_batch((point(),), target_callback=lambda entry: order.append(entry.result.cap_path))
        self.assertEqual(order, ["saved.cap", "cleanup"])
        self.assertEqual(result.results, (saved(),))
        self.assertEqual(result.cleanup_errors, ("monitor", "directory"))
        self.assertEqual(result.status, "failed")

    def test_cancel_during_final_cleanup_retains_result(self):
        self.backend._finish_capture_task.side_effect = lambda *args: self.event.set()
        result = self.run_batch((point(),))
        self.assertTrue(result.cancelled)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.results[0].result.cap_path, "saved.cap")

    def test_cancel_after_saved_target_never_starts_next_or_reports_success(self):
        messages = Mock()
        result = self.run_batch(target_callback=lambda entry: self.event.set(), message_callback=messages)
        self.assertTrue(result.cancelled)
        self.assertEqual(len(result.results), 1)
        self.backend._capture_single_handshake.assert_called_once()
        self.assertNotIn("success", [call.args[1] for call in messages.call_args_list])

    def test_auto_idle_rejection_stops_manual_continues(self):
        rejected = HandshakeTargetResult(point(), error="no idle", error_code="idle_radio_unavailable")
        for automatic in (True, False):
            self.backend._capture_single_handshake.reset_mock()
            self.backend._capture_single_handshake.side_effect = [(rejected, False), (saved(2), False)]
            result = self.run_batch(stop_on_idle_unavailable=automatic)
            self.assertEqual(len(result.results), 1 if automatic else 2)
            self.assertEqual(result.status, "idle_radio_unavailable" if automatic else "completed")

    def test_real_target_preparation_returns_idle_code_and_cleanup_errors(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True)
        backend._find_scan_radio = Mock(side_effect=IdleRadioUnavailable("no idle"))
        backend._restore_task_wireless = Mock(return_value=["restore failed"])
        entry, retry = backend._capture_single_handshake(None, "s", {}, ".", point(), 0, 1, 1, self.event, None)
        self.assertFalse(retry)
        self.assertEqual(entry.error_code, "idle_radio_unavailable")
        self.assertEqual(entry.cleanup_errors, ("restore failed",))

    def test_target_cleanup_failure_stops_with_saved_products(self):
        entry = replace(saved(), cleanup_errors=("restore failed",))
        self.backend._capture_single_handshake.return_value = entry, False
        result = self.run_batch()
        self.assertEqual(result.results, (entry,))
        self.assertEqual(result.cleanup_errors, ("restore failed",))
        self.assertEqual(result.status, "failed")

    def test_old_unknown_file_retained_when_later_round_has_no_result(self):
        self.options["handshake_rounds"] = 2
        self.backend._capture_single_handshake.side_effect = [
            (saved(verdict="unknown", path="earlier.cap"), True),
            (saved(verdict="none", path=""), True),
        ]
        result = self.run_batch((point(),))
        self.assertEqual(result.retained_results[0].result.cap_path, "earlier.cap")
        self.assertEqual(result.results[0].result.verdict, "none")

    def test_useless_unknown_drops_file_but_stays_retryable(self):
        from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult
        self.backend._capture_single_handshake = OpenWrtCaptureBackend._capture_single_handshake.__get__(self.backend)
        self.backend._find_scan_radio = Mock(return_value="phy0")
        self.backend._maybe_takeover = Mock(return_value=None)
        self.backend.radio_session = Mock()
        self.backend._restore_task_wireless = Mock(return_value=[])
        self.backend.handshake_capture = Mock()
        target = point()
        self.backend.handshake_capture.capture_passive.return_value = HandshakeCaptureResult(
            "local.cap", target.bssid, target.ssid, verdict="unknown", verdict_detail="fixture detail")
        entry, retry = self.backend._capture_single_handshake(
            Mock(), "session", {"resolved_output_dir": "."}, ".", target, 0, 1, 1, Event(), None)
        self.assertEqual(entry.result.cap_path, "")
        self.assertTrue(entry.result.verdict_detail.endswith("未保留文件。"))
        self.assertTrue(retry)
        self.assertEqual(entry.error_code, "")

    def test_usable_unknown_flows_to_save_chain(self):
        from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult
        self.backend._capture_single_handshake = OpenWrtCaptureBackend._capture_single_handshake.__get__(self.backend)
        self.backend._find_scan_radio = Mock(return_value="phy0")
        self.backend._maybe_takeover = Mock(return_value=None)
        self.backend.radio_session = Mock()
        self.backend._restore_task_wireless = Mock(return_value=[])
        self.backend.handshake_capture = Mock()
        target = point()
        self.backend.handshake_capture.capture_passive.return_value = HandshakeCaptureResult(
            "local.cap", target.bssid, target.ssid, verdict="unknown",
            verdict_detail="fixture detail", has_usable_frames=True)
        with patch(BACKEND + ".finalize_result_file", return_value="/out/x.cap"), patch(
                BACKEND + "._convert_handshake_products", return_value=("", "", "", "")), patch(
                BACKEND + "._maybe_drop_raw_cap", return_value="/out/x.cap"):
            entry, retry = self.backend._capture_single_handshake(
                Mock(), "session", {"resolved_output_dir": "."}, ".", target, 0, 1, 1, Event(), None)
        self.assertEqual(entry.result.cap_path, "/out/x.cap")
        self.assertTrue(retry)

    def test_later_exception_or_disconnect_preserves_completed_entries(self):
        self.backend._capture_single_handshake.side_effect = [(saved(), False), RuntimeError("later failed")]
        result = self.run_batch()
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.results, (saved(),))
        self.backend._capture_single_handshake.side_effect = None
        result = self.run_batch(target_callback=lambda entry: setattr(self.backend.ssh_client, "connected", False))
        self.assertEqual(result.status, "disconnected")
        self.assertFalse(result.cancelled)
        self.assertEqual(result.results, (saved(),))
        self.assertEqual(result.planned_total, 2)

    def test_first_target_disconnect_keeps_plan_and_deduplicates_cleanup(self):
        from modules.capture_services.backends.openwrt_backend import _BatchInterrupted
        self.backend._capture_single_handshake.side_effect = _BatchInterrupted(
            "original channel timeout", "disconnected", ("stop pending", "interface pending"),
        )
        self.backend._finish_capture_task.side_effect = CaptureCleanupError(
            "finish failed", ("stop pending", "interface pending", "directory pending"),
        )
        batch = self.run_batch()
        self.assertEqual(batch.planned_total, 2)
        self.assertEqual(batch.results, ())
        self.assertEqual(batch.status, "disconnected")
        self.assertEqual(batch.note, "original channel timeout")
        self.assertEqual(batch.cleanup_errors, ("stop pending", "interface pending", "directory pending"))

    def test_real_target_separates_primary_error_from_stop_failure(self):
        self.backend._capture_single_handshake = OpenWrtCaptureBackend._capture_single_handshake.__get__(self.backend)
        self.backend._find_scan_radio = Mock(return_value="phy0")
        self.backend._maybe_takeover = Mock(return_value=None)
        self.backend.radio_session = Mock()
        self.backend._restore_task_wireless = Mock(return_value=["interface pending"])

        def capture(*args, **kwargs):
            self.backend.ssh_client.connected = False
            raise CaptureCleanupError("original timeout; stop pending", ("stop pending",),
                                      primary_error="original timeout")

        self.backend.handshake_capture = Mock()
        self.backend.handshake_capture.capture_passive.side_effect = capture
        batch = self.run_batch()
        self.assertEqual(batch.status, "disconnected")
        self.assertIn("original timeout", batch.note)
        self.assertNotIn("stop pending", batch.note)
        self.assertEqual(batch.cleanup_errors, ("stop pending", "interface pending"))
        self.assertEqual(batch.planned_total, 2)

    def test_execution_timeout_stops_batch_without_invalidating_login(self):
        from modules.capture_services.openwrt.command_runner import CommandExecutionTimeout, RemoteCommandResult
        self.backend._capture_single_handshake = OpenWrtCaptureBackend._capture_single_handshake.__get__(self.backend)
        self.backend._find_scan_radio = Mock(return_value="phy0")
        self.backend._maybe_takeover = Mock(return_value=None)
        self.backend.radio_session = Mock()
        self.backend._restore_task_wireless = Mock(return_value=[])
        self.backend.handshake_capture = Mock()
        error = CommandExecutionTimeout(RemoteCommandResult("deauth_client", -1, timed_out=True))
        self.backend.handshake_capture.capture_passive.side_effect = CaptureCleanupError(
            "timeout; stop pending", ("stop pending",), primary_error=error)
        with patch("modules.capture_services.capture_logging.save_ssh_failure", return_value=""):
            batch = self.run_batch()
        self.assertEqual(batch.status, "command_timeout")
        self.assertEqual(batch.planned_total, 2)
        self.assertEqual(batch.results, ())
        self.assertEqual(batch.cleanup_errors, ("stop pending",))
        self.assertTrue(self.backend.ssh_client.connected)
        self.backend.handshake_capture.capture_passive.assert_called_once()

    def test_later_execution_timeout_preserves_saved_result(self):
        from modules.capture_services.backends.openwrt_backend import _BatchInterrupted
        self.backend._capture_single_handshake.side_effect = [
            (saved(), False), _BatchInterrupted("execution timeout", "command_timeout", ()),
        ]
        batch = self.run_batch((point(), point(2), point(3)))
        self.assertEqual(batch.status, "command_timeout")
        self.assertEqual(batch.results, (saved(),))
        self.assertEqual(batch.planned_total, 3)
        self.assertEqual(self.backend._capture_single_handshake.call_count, 2)


class ManualTerminalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from modules.capture_services.capture_service import CaptureService
        self.service = CaptureService()
        self.service.router_signals._try_auto_refresh = Mock()
        self.service.openwrt_backend.ssh_client = SimpleNamespace(connected=True)
        self.service.openwrt_backend.snapshot = OpenWrtSessionSnapshot(
            connection_state=OpenWrtConnectionState.CONNECTED, access_points=(point(),),
        )
        self.service._notify_task_result = Mock()
        self.service._maybe_auto_open_dir = Mock()
        self.messages = []
        self.service.messageGenerated.connect(lambda text, level: self.messages.append((text, level)))

    def tearDown(self):
        self.app.processEvents()

    def test_cancel_and_late_cancel_preserve_artifacts_without_success_notice(self):
        for returned_cancel in (True, False):
            self.service.task_controller.begin("handshake", "s")
            if not returned_cancel:
                self.service.cancel_openwrt_task()
            self.service._on_openwrt_handshakes_succeeded(HandshakeBatchResult(returned_cancel, (saved(),)))
            self.assertEqual(self.service.openwrt_snapshot.artifacts[0].path, "saved.cap")
            self.assertEqual(len(self.service.openwrt_snapshot.artifacts), 1)
            self.assertNotEqual(self.messages[-1][1], "success")
        self.service._notify_task_result.assert_not_called()
        self.service._maybe_auto_open_dir.assert_not_called()

    def test_cleanup_error_is_visible_and_success_still_opens_when_normal(self):
        self.service.task_controller.begin("handshake", "s")
        self.service._on_openwrt_handshakes_succeeded(HandshakeBatchResult(
            False, (saved(),), status="failed", cleanup_errors=("restore failed",),
        ))
        self.assertEqual(self.service.openwrt_snapshot.cleanup_errors, ("restore failed",))
        self.assertIn("restore failed", self.service.openwrt_snapshot.last_error)
        self.assertEqual(self.messages[-1][1], "error")
        self.service._maybe_auto_open_dir.assert_not_called()
        self.service.task_controller.begin("handshake", "next")
        self.service._on_openwrt_handshakes_succeeded(HandshakeBatchResult(False, (saved(),)))
        self.service._maybe_auto_open_dir.assert_called_once_with(True)
        self.assertEqual(self.messages[-1][1], "success")

    def test_interrupted_summary_uses_plan_and_reports_each_error_once(self):
        for entries, expected in (((), "0/3"), ((saved(),), "1/3")):
            self.service.task_controller.begin("handshake", "summary")
            self.service._on_openwrt_handshakes_succeeded(HandshakeBatchResult(
                False, entries, note="original timeout", status="disconnected",
                cleanup_errors=("stop pending", "stop pending", "interface pending"),
                planned_total=3,
            ))
            text = self.messages[-1][0]
            self.assertIn(expected, text)
            self.assertEqual(text.count("original timeout"), 1)
            self.assertEqual(text.count("stop pending"), 1)
            self.assertEqual(text.count("interface pending"), 1)
        self.assertEqual(self.service.openwrt_snapshot.artifacts[0].path, "saved.cap")
        self.service._maybe_auto_open_dir.assert_not_called()


if __name__ == "__main__":
    unittest.main()
