"""自动授权扫描计划的离线测试，所有远端协作者均替换为 mock。"""

import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock, patch

from modules.capture_services.auto_handshake import AutoHandshakeRequest, prepare_auto_scan
from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
from modules.capture_services.openwrt.models import AccessPointCaptureState, AccessPointInfo, ClientInfo
from modules.capture_services.openwrt.wifi_scanner import WifiScanResult, WifiScanUpdate


def point(index=1, **changes):
    """生成隔离测试用网络模型，绝不连接实际目标。"""
    return replace(AccessPointInfo(
        bssid=f"02:00:00:00:00:{index:02X}", ssid="fixture", channel=6,
        encryption="WPA2 CCMP PSK", selected=True,
        clients=(ClientInfo("02:00:00:00:01:01"),),
    ), **changes)


class AutoScanTests(unittest.TestCase):
    """验证阶段 A 的准入、筛选与生命周期边界，不启用产品入口。"""

    def setUp(self):
        self.event = Event()
        self.backend = Mock()
        self.progress = Mock()
        self.message = Mock()

    def run_plan(self, authorized, scanned, settings=None, completed=()):
        request = AutoHandshakeRequest.from_selection(authorized, settings or {}, completed)
        self.backend.scan_wifi.return_value = WifiScanResult(tuple(scanned), "deleted-scan.csv")
        result = prepare_auto_scan(self.backend, request, self.event, self.progress, self.message)
        self.backend.capture_handshakes_passive.assert_not_called()
        return result

    def test_empty_or_unselected_scope_rejected_before_scan(self):
        for selected in ((), (point(selected=False),)):
            with self.assertRaises(ValueError):
                self.run_plan(selected, (point(),))
        self.backend.scan_wifi.assert_not_called()

    def test_invalid_and_conflicting_authorization_rejected(self):
        for selected in ((point(bssid="bad"),), (point(), point(channel=11))):
            with self.assertRaises(ValueError):
                self.run_plan(selected, ())
        self.backend.scan_wifi.assert_not_called()

    def test_outside_same_ssid_never_queued_and_case_normalized(self):
        selected = point(10, bssid="02:00:00:00:00:0a", clients=())
        current = point(10, ssid="renamed")
        result = self.run_plan((selected,), (point(11), current, current))
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.targets, (current,))
        self.assertFalse(hasattr(result, "csv_path"))

    def test_skip_reasons_and_completed_memory(self):
        selected = tuple(point(i) for i in range(1, 9))
        scanned = (
            point(1, clients=()), point(2),
            point(3, capture_state=AccessPointCaptureState.CAPTURED),
            point(5, encryption="WPA3 SAE"), point(6, channel=0),
            point(7, band="5G", channel=36), point(8), point(8, channel=11),
        )
        result = self.run_plan(selected, scanned, completed=(point(2).bssid,))
        self.assertEqual(result.status, "no_targets")
        self.assertEqual([entry.reason for entry in result.skipped], [
            "no_clients", "already_completed", "already_completed", "not_found",
            "unsupported_encryption", "invalid_channel", "different_band",
            "conflicting_scan_records",
        ])

    def test_captured_selection_remembered_after_rescan(self):
        result = self.run_plan(
            (point(capture_state=AccessPointCaptureState.CAPTURED),), (point(),),
        )
        self.assertEqual(result.skipped[0].reason, "already_completed")

    def test_empty_final_scan_does_not_reuse_initial_clients(self):
        result = self.run_plan((point(),), ())
        self.assertEqual(result.status, "no_targets")
        self.assertEqual(result.targets, ())
        self.assertEqual(result.skipped[0].reason, "not_found")

    def test_request_freezes_selection_and_settings(self):
        selection = [point()]
        settings = {"scan_seconds": 24}
        request = AutoHandshakeRequest.from_selection(selection, settings)
        selection.append(point(2))
        settings["scan_seconds"] = 120
        options = request.backend_settings()
        options["active_deauth"] = True
        self.assertEqual(request.authorized, (point(),))
        self.assertEqual(request.scan_seconds, 24)
        self.assertFalse(request.backend_settings()["active_deauth"])

    def test_invalid_time_or_band_rejected_before_scan(self):
        for settings in ({"scan_seconds": "bad"}, {"idle_timeout_seconds": None}, {"band": "6G"}):
            with self.assertRaises(ValueError):
                self.run_plan((point(),), (point(),), settings)
        self.backend.scan_wifi.assert_not_called()

    def test_forced_policy_and_bounded_times_do_not_mutate_settings(self):
        settings = {
            "active_deauth": True, "idle_radio_only": False, "allow_radio_takeover": True,
            "handshake_rounds_infinite": True, "handshake_rounds": 99,
            "scan_seconds": 999, "idle_timeout_seconds": 0, "refresh_seconds": 999,
            "password_dictionary": "not-used", "pmkid_active_beacon": True,
            "resolved_output_dir": "fixture-output", "auto_open_dir": False,
            "keep_raw_capture": False, "generate_22000": False,
        }
        before = dict(settings)
        self.run_plan((point(),), (point(),), settings)
        args = self.backend.scan_wifi.call_args.args
        options = args[1]
        self.assertTrue(options["idle_radio_only"])
        for key in ("active_deauth", "allow_radio_takeover", "handshake_rounds_infinite"):
            self.assertIs(options[key], False)
        self.assertEqual(options["handshake_rounds"], 1)
        self.assertEqual((options["scan_seconds"], options["idle_timeout_seconds"], options["refresh_seconds"]), (120, 180, 120))
        self.assertNotIn("password_dictionary", options)
        self.assertNotIn("pmkid_active_beacon", options)
        self.assertEqual(options["resolved_output_dir"], "fixture-output")
        self.assertEqual(settings, before)
        self.assertIs(args[2], self.event)
        self.assertIs(args[4], self.message)

    def test_cancellation_at_each_stage_boundary(self):
        request = AutoHandshakeRequest.from_selection((point(),), {})
        for boundary in ("before", "initial_progress", "scan", "filtering"):
            with self.subTest(boundary=boundary):
                event = Event()
                backend = Mock()
                if boundary == "before":
                    event.set()

                def scan(*args):
                    if boundary == "scan":
                        event.set()
                    return WifiScanResult((point(),), "unused")

                def progress(update):
                    if ((boundary == "initial_progress" and update.stage == "scanning")
                            or (boundary == "filtering" and update.stage == "filtering")):
                        event.set()

                backend.scan_wifi.side_effect = scan
                result = prepare_auto_scan(backend, request, event, progress, self.message)
                self.assertEqual(result.status, "cancelled")
                self.assertEqual(result.targets, ())
                if boundary in {"before", "initial_progress"}:
                    backend.scan_wifi.assert_not_called()

    def test_scan_and_cleanup_failure_cannot_generate_plan(self):
        request = AutoHandshakeRequest.from_selection((point(),), {})
        for error in ("scan failed", "cleanup failed"):
            self.backend.scan_wifi.side_effect = RuntimeError(error)
            result = prepare_auto_scan(self.backend, request, self.event, self.progress, self.message)
            self.assertEqual(result.status, "failed")
            self.assertIn(error, result.detail)
            self.assertFalse(result.targets)

    def test_cancelled_exception_preserves_diagnostic(self):
        request = AutoHandshakeRequest.from_selection((point(),), {})

        def fail(*args):
            self.event.set()
            raise RuntimeError("cleanup failed")

        self.backend.scan_wifi.side_effect = fail
        result = prepare_auto_scan(self.backend, request, self.event, self.progress, self.message)
        self.assertEqual(result.status, "cancelled")
        self.assertIn("cleanup failed", result.detail)

    def test_real_scan_backend_policy_and_cleanup_wiring(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = Mock(connected=True)
        backend.workspace_manager = Mock()
        backend.radio_session = Mock()
        backend.wifi_scanner = Mock()
        backend._find_scan_radio = Mock(return_value="fixture-phy")
        backend._finish_capture_task = Mock()
        workspace = Mock()
        request = AutoHandshakeRequest.from_selection((point(),), {})

        def scan(*args):
            args[-1](WifiScanUpdate(1, 24, (point(2),)))
            return WifiScanResult((point(),), "already-removed")

        backend.wifi_scanner.scan.side_effect = scan
        with patch("modules.capture_services.backends.openwrt_backend.local_session_root", return_value="fixture-root"), patch(
            "modules.capture_services.backends.openwrt_backend.CaptureWorkspaceFactory.create", return_value=workspace,
        ) as factory:
            result = prepare_auto_scan(backend, request, self.event, self.progress, self.message)
            first_id = factory.call_args.args[0]
            prepare_auto_scan(backend, request, self.event, self.progress, self.message)
            self.assertNotEqual(first_id, factory.call_args.args[0])
        self.assertEqual(result.status, "ready")
        backend._finish_capture_task.assert_called_with(workspace, None)
        self.assertTrue(backend._find_scan_radio.call_args.kwargs["idle_radio_only"])
        self.assertTrue(backend.radio_session.create.call_args.kwargs["idle_radio_only"])
        self.assertEqual([call.args[0].stage for call in self.progress.call_args_list[:3]], [
            "scanning", "scanning", "filtering",
        ])

    def test_no_idle_radio_ends_scan_with_cleanup(self):
        from modules.capture_services.openwrt.radio_policy import IdleRadioUnavailable

        backend = OpenWrtCaptureBackend()
        backend.ssh_client = Mock(connected=True)
        backend.wifi_scanner = Mock()
        backend._find_scan_radio = Mock(side_effect=IdleRadioUnavailable("no idle radio"))
        backend._finish_capture_task = Mock()
        request = AutoHandshakeRequest.from_selection((point(),), {})
        with patch("modules.capture_services.backends.openwrt_backend.local_session_root", return_value="fixture-root"):
            result = prepare_auto_scan(backend, request, self.event, self.progress, self.message)
        self.assertEqual(result.status, "idle_radio_unavailable")
        self.assertIn("尚未开始", result.detail)
        backend.wifi_scanner.scan.assert_not_called()
        backend._finish_capture_task.assert_called_once()


if __name__ == "__main__":
    unittest.main()
