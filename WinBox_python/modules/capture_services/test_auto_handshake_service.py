"""真实 Qt worker/服务的自动单轮回归，远端和本机网络边界全部 mock。"""

import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, enumerate as threads, get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from modules.capture_services.capture_service import CaptureService
from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult, HandshakeCaptureUpdate
from modules.capture_services.openwrt.models import (
    CaptureArtifact, DependencyInfo, DependencyState, OpenWrtConnectionState, OpenWrtSessionSnapshot,
)
from modules.capture_services.openwrt.radio_policy import IdleRadioUnavailable
from modules.capture_services.openwrt.wifi_scanner import WifiScanResult, WifiScanUpdate
from modules.capture_services.test_auto_handshake import point
from modules.config_services.capture_settings_manager import CaptureSettingsManager

BACKEND = "modules.capture_services.backends.openwrt_backend"
AUTO = "modules.capture_services.auto_handshake_service"


class AutoServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = CaptureService()
        self.service.router_signals._try_auto_refresh = Mock()
        self.service._notify_task_result = Mock()
        self.service._maybe_auto_open_dir = Mock()
        self.backend = self.service.openwrt_backend
        self.backend.ssh_client = SimpleNamespace(connected=True)
        self.backend.snapshot = OpenWrtSessionSnapshot(
            connection_state=OpenWrtConnectionState.CONNECTED, host_fingerprint="fixture-key",
            access_points=(point(clients=()), point(2), point(3)),
            dependencies=tuple(DependencyInfo(key, key, DependencyState.READY) for key in ("scan", "handshake", "sftp")),
            artifacts=(CaptureArtifact("handshake_cap", "earlier.cap", verified=True),),
        )
        self.backend._find_scan_radio = Mock(return_value="fixture-phy")
        self.backend._notify_signal_changed = Mock()
        self.backend.radio_session = Mock()
        self.backend.workspace_manager = Mock()
        self.backend.workspace_manager.create.side_effect = lambda workspace, event: workspace.local_dir.mkdir(parents=True)
        self.backend.workspace_manager.cleanup_remote.return_value = True
        self.backend.wifi_scanner = Mock()
        self.backend.wifi_scanner.scan.side_effect = self.scan
        self.backend.handshake_capture = Mock()
        self.backend.handshake_capture.capture_passive.side_effect = self.capture
        self.service.set_verified_history({point(3).bssid: {"cap_path": "completed.cap"}})
        self.settings = {"output_dir": self.tmp.name, "auto_open_dir": False, "scan_seconds": 5,
                         "idle_timeout_seconds": 5, "active_deauth": True, "handshake_rounds_infinite": True}
        self.gate = None
        self.capture_threads = []
        self.events = []
        self.messages = []
        self.service.openwrtSnapshotChanged.connect(lambda snapshot: self.events.append(snapshot))
        self.service.messageGenerated.connect(lambda text, level: self.messages.append((text, level)))
        for target, values in (
            ("modules.capture_services.verified_results.check_local_files", {"return_value": {}}),
            (AUTO + ".get_connected_wifi_band", {"return_value": ("", "", 0)}),
            (BACKEND + ".local_session_root", {"return_value": Path(self.tmp.name) / "work"}),
            (BACKEND + "._convert_handshake_products", {"return_value": ("", "", "", "")}),
        ):
            p = patch(target, **values)
            p.start()
            self.addCleanup(p.stop)

    def scan(self, *args):
        self.capture_threads.append(get_ident())
        args[-1](WifiScanUpdate(5, 5, (point(), point(2, clients=()), point(3), point(99))))
        return WifiScanResult((point(), point(2, clients=()), point(3), point(99)), "temporary.csv")

    def capture(self, workspace, interface, session, target, seconds, manager, event, progress, active, tag, heal):
        self.capture_threads.append(get_ident())
        self.assertFalse(active)
        self.assertEqual(seconds, 5)
        progress(HandshakeCaptureUpdate(1, 5))
        if self.gate is not None:
            self.assertTrue(self.gate.wait(3), "test gate timed out")
        raw = workspace.local_dir / (tag + ".cap")
        raw.write_bytes(b"mock captured product")
        progress(HandshakeCaptureUpdate(5, 5, stage="analyzing"))
        return HandshakeCaptureResult(str(raw), target.bssid, target.ssid, "m1m2", "fixture result")

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(predicate(), "Qt condition did not complete within five seconds")

    def finish(self):
        self.wait_for(lambda: not self.service._openwrt_workers)
        self.assertFalse(self.service.task_controller.busy)

    def start(self):
        request = self.service.auto_handshake.prepare(self.settings)
        self.assertTrue(self.service.auto_handshake.start(request))
        return request

    def tearDown(self):
        if self.service._openwrt_workers:
            self.service.cancel_openwrt_task()
            if self.gate is not None:
                self.gate.set()
            self.finish()
        self.app.processEvents()

    def test_whole_round_real_backend_keeps_one_slot_and_results(self):
        self.gate = Event()
        main_thread = get_ident()
        self.start()
        self.wait_for(lambda: self.service.openwrt_snapshot.auto_stage == "capturing")
        self.assertFalse(self.service.scan_openwrt_wifi_async(self.settings))
        self.assertFalse(self.service.capture_openwrt_handshakes_async(self.settings, (point().bssid,)))
        self.assertFalse(self.service.disconnect_openwrt_async())
        with self.assertRaises(ValueError):
            self.service.auto_handshake.prepare(self.settings)
        self.service.set_openwrt_selected_bssids(())
        self.assertTrue(self.service.openwrt_snapshot.access_points[0].selected)
        self.gate.set()
        self.finish()
        snapshot = self.service.openwrt_snapshot
        self.assertEqual(snapshot.auto_outcome, "completed")
        self.assertEqual(self.backend.handshake_capture.capture_passive.call_count, 1)
        self.assertEqual(self.backend.handshake_capture.capture_passive.call_args.args[3].bssid, point().bssid)
        self.assertEqual(len(snapshot.artifacts), 2)
        self.assertTrue(Path(snapshot.artifacts[-1].path).is_file())
        self.assertEqual(snapshot.artifacts[0].path, "earlier.cap")
        self.assertEqual(dict(snapshot.auto_skipped)[point(2).bssid], "no_clients")
        self.assertEqual(dict(snapshot.auto_skipped)[point(3).bssid], "already_completed")
        self.assertEqual(snapshot.access_points[1].clients, ())
        self.assertTrue(all(thread != main_thread for thread in self.capture_threads))
        active = [s for s in self.events if s.task_state not in {"idle", "failed"}]
        self.assertEqual(len({s.session_id for s in active}), 1)
        self.assertEqual({s.task_type.value for s in active}, {"auto_handshake"})
        phases = {s.auto_stage for s in active}
        self.assertTrue({"scanning", "filtering", "capturing", "analyzing", "saving", "cleaning"} <= phases)
        workspaces = [call.args[0] for call in self.backend.workspace_manager.create.call_args_list]
        self.assertEqual(len(workspaces), 2)
        self.assertNotEqual(workspaces[0].local_dir, workspaces[1].local_dir)
        self.assertEqual(workspaces[0].local_dir.parent, workspaces[1].local_dir.parent)
        self.assertFalse(any(w.local_dir.exists() for w in workspaces))
        self.assertEqual(self.backend.radio_session.create.call_count, 2)
        for call in self.backend.radio_session.create.call_args_list:
            self.assertTrue(call.kwargs["idle_radio_only"])

    def test_scan_failure_and_no_targets_never_capture(self):
        for failure in (True, False):
            with self.subTest(failure=failure):
                self.backend.wifi_scanner.scan.side_effect = RuntimeError("scan failed") if failure else None
                self.backend.wifi_scanner.scan.return_value = WifiScanResult((point(99),), "unused")
                self.start()
                self.finish()
                self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "failed" if failure else "no_targets")
        self.backend.handshake_capture.capture_passive.assert_not_called()

    def test_scan_cleanup_error_is_structured_and_blocks_capture(self):
        self.backend.workspace_manager.cleanup_remote.return_value = False
        self.start()
        self.finish()
        self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "failed")
        self.assertTrue(self.service.openwrt_snapshot.cleanup_errors)
        self.backend.handshake_capture.capture_passive.assert_not_called()

    def test_cancel_at_scan_transition_and_immediate_start(self):
        for stage in ("filtering", ""):
            event_triggered = []

            def cancel(snapshot):
                if (snapshot.task_type.value == "auto_handshake" and snapshot.task_state == "starting" if not stage
                        else snapshot.auto_stage == stage and snapshot.task_state == "capturing"):
                    event_triggered.append(self.service.cancel_openwrt_task())

            self.service.openwrtSnapshotChanged.connect(cancel)
            self.start()
            self.finish()
            self.service.openwrtSnapshotChanged.disconnect(cancel)
            self.assertIn(True, event_triggered)
            self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "cancelled")
        self.service._notify_task_result.assert_not_called()
        self.service._maybe_auto_open_dir.assert_not_called()

    def test_cancel_in_capture_keeps_landed_result_without_success(self):
        self.gate = Event()
        self.start()
        self.wait_for(lambda: self.service.openwrt_snapshot.auto_stage == "capturing")
        self.assertTrue(self.service.cancel_openwrt_task())
        self.gate.set()
        self.finish()
        self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "cancelled")
        self.assertEqual(len(self.service.openwrt_snapshot.artifacts), 2)
        self.assertNotEqual(self.messages[-1][1], "success")
        self.service._notify_task_result.assert_not_called()
        self.service._maybe_auto_open_dir.assert_not_called()

    def test_final_capture_cleanup_failure_keeps_product_and_error(self):
        self.backend.workspace_manager.cleanup_remote.side_effect = [True, False]
        self.start()
        self.finish()
        snapshot = self.service.openwrt_snapshot
        self.assertEqual(snapshot.auto_outcome, "failed")
        self.assertTrue(snapshot.cleanup_errors)
        self.assertEqual(len(snapshot.artifacts), 2)
        self.assertTrue(Path(snapshot.artifacts[-1].path).exists())
        self.service._maybe_auto_open_dir.assert_not_called()

    def test_idle_rejection_in_capture_stops_whole_round(self):
        self.backend.wifi_scanner.scan.side_effect = lambda *args: WifiScanResult((point(), point(2)), "unused")
        self.backend._find_scan_radio.side_effect = ["fixture-phy", IdleRadioUnavailable("no idle radio")]
        self.start()
        self.finish()
        self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "idle_radio_unavailable")
        self.assertEqual(self.backend._find_scan_radio.call_count, 2)
        self.backend.handshake_capture.capture_passive.assert_not_called()

    def test_unprepared_changed_scope_and_disabled_features_refused(self):
        with self.assertRaises(ValueError):
            self.service.auto_handshake.start(None)
        request = self.service.auto_handshake.prepare(self.settings)
        self.service.set_openwrt_selected_bssids((point(2).bssid,))
        with self.assertRaises(ValueError):
            self.service.auto_handshake.start(request)
        with self.assertRaises(ValueError):
            self.service.auto_handshake.prepare(dict(self.settings, enabled_features={"scan": False}))
        self.assertFalse(self.service.task_controller.busy)

    def test_same_band_check_is_background_and_blocks_scan(self):
        threads = []
        with patch(AUTO + ".get_connected_wifi_band", side_effect=lambda: (threads.append(get_ident()) or ("2.4G", "private", 6))):
            self.start()
            self.finish()
        self.assertNotEqual(threads[0], get_ident())
        self.backend.wifi_scanner.scan.assert_not_called()
        self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "failed")

    def test_auto_open_directory_respects_saved_preference(self):
        self.service._maybe_auto_open_dir = lambda produced: CaptureService._maybe_auto_open_dir(self.service, produced)
        with patch("modules.capture_services.capture_service.QDesktopServices.openUrl", return_value=True) as opened:
            for enabled in (False, True):
                self.service.set_openwrt_access_points((point(),))
                self.service.set_verified_history({})
                self.settings["auto_open_dir"] = enabled
                self.start()
                self.finish()
                self.assertEqual(opened.call_count, int(enabled))
            self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), CaptureSettingsManager.normalized_output_dir(self.tmp.name))

    def test_cancel_queued_success_still_keeps_product_and_cleanup_error(self):
        from modules.capture_services.auto_handshake import AutoScanPlan
        from modules.capture_services.auto_handshake_service import AutoHandshakeResult
        from modules.capture_services.backends.openwrt_backend import HandshakeBatchResult
        from modules.capture_services.test_handshake_batch_contract import saved

        with patch.object(self.service, "_start_openwrt_worker"):
            self.start()
        self.service.cancel_openwrt_task()
        self.service.auto_handshake._finished(AutoHandshakeResult(
            AutoScanPlan("ready", targets=(point(),)),
            HandshakeBatchResult(False, (saved(),), cleanup_errors=("cleanup failed",)),
        ))
        snapshot = self.service.openwrt_snapshot
        self.assertEqual(snapshot.auto_outcome, "cancelled")
        self.assertEqual(snapshot.cleanup_errors, ("cleanup failed",))
        self.assertEqual(snapshot.artifacts[-1].path, "saved.cap")
        self.assertNotEqual(self.messages[-1][1], "success")
        self.service._notify_task_result.assert_not_called()
        self.service._maybe_auto_open_dir.assert_not_called()

    def test_real_parallel_service_keeps_one_slot_and_shutdown_waits_for_lanes(self):
        from modules.capture_services.parallel_handshake import RadioCapability, _RadioBackend

        self.settings["auto_parallel_radios"] = True
        self.service.set_openwrt_access_points((point(), point(2)))
        self.service.set_verified_history({})
        self.backend.wifi_scanner.scan.side_effect = lambda *args: WifiScanResult((point(), point(2)), "unused")
        self.backend.ssh_client.close = Mock()
        self.gate = Event()
        barrier = Barrier(2)
        entered = Event()
        units = []

        def make_unit(ssh, capability):
            unit = _RadioBackend(ssh, capability)
            unit._find_scan_radio = Mock(return_value=capability.phy)
            unit.radio_session = Mock()
            unit.radio_session.create.return_value = SimpleNamespace(interface=capability.phy)
            unit.workspace_manager = Mock()
            unit.workspace_manager.create.side_effect = lambda workspace, event: workspace.local_dir.mkdir(parents=True)
            unit.workspace_manager.cleanup_remote.return_value = True
            unit.handshake_capture = Mock()

            def capture(*args):
                barrier.wait(3)
                entered.set()
                return self.capture(*args)

            unit.handshake_capture.capture_passive.side_effect = capture
            units.append(unit)
            return unit

        radios = tuple(RadioCapability(f"phy{i}", frozenset({("2.4G", 6)})) for i in range(2))
        with patch("modules.capture_services.parallel_handshake.discover_idle_radios", return_value=(radios, ())), patch(
            "modules.capture_services.parallel_handshake._RadioBackend", side_effect=make_unit,
        ):
            self.start()
            self.wait_for(entered.is_set)
            self.assertEqual(len(self.service._openwrt_workers), 1)
            self.assertFalse(self.service.disconnect_openwrt_async())
            self.assertFalse(self.service.scan_openwrt_wifi_async(self.settings))
            started = time.monotonic()
            self.service.shutdown()
            self.assertLess(time.monotonic() - started, 0.2)
            self.backend.ssh_client.close.assert_not_called()
            self.assertTrue(self.service.is_busy)
            self.gate.set()
            self.finish()
        self.backend.ssh_client.close.assert_called_once()
        self.assertEqual(len(units), 2)
        self.assertTrue(all(u.radio_session.restore.called for u in units))
        self.assertFalse(any(t.name.startswith("WinBoxRadio") for t in threads()))
        self.assertEqual(self.service.openwrt_snapshot.auto_outcome, "cancelled")
        self.assertEqual(len(self.service.openwrt_snapshot.artifacts), 3)
        self.assertFalse(self.service.is_busy)
        self.service._notify_task_result.assert_not_called()


if __name__ == "__main__":
    unittest.main()
