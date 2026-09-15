"""本地完成标记核验：路径、元数据边界、真实 Qt worker 与持久回放。"""

import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from modules.capture_services.capture_service import CaptureService
from modules.capture_services.backends.openwrt_backend import HandshakeBatchResult
from modules.capture_services.openwrt.models import (
    AccessPointCaptureState as State, CaptureArtifact, DependencyInfo, DependencyState,
    OpenWrtConnectionState, OpenWrtSessionSnapshot,
)
from modules.capture_services.openwrt.wifi_scanner import WifiScanResult, WifiScanUpdate
from modules.capture_services.test_auto_handshake import point
from modules.capture_services.verified_results import check_verified_results
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.config_services.verified_result_paths import (
    bounded_paths, history_paths, portable_result_path, resolve_result_path,
)
from modules.platform_services.file_presence import FilePresence, check_local_files

POLICY = "modules.capture_services.verified_results"
PATHS = "modules.config_services.verified_result_paths"
PLATFORM = "modules.platform_services.file_presence"
ROOTS = {"{APP_DIR}": r"C:\fixture\app", "{USER_DOWNLOADS}": r"C:\fixture\Downloads",
         "{USER_HOME}": r"C:\fixture"}
AP = point().bssid
RAW = r"{APP_DIR}\saved.cap"
CONVERTED = r"{APP_DIR}\saved.22000"


class PathTests(unittest.TestCase):
    def setUp(self):
        p = patch(PATHS + ".token_roots", return_value=ROOTS)
        p.start()
        self.addCleanup(p.stop)

    def test_tokens_and_absolute_paths_are_lexical(self):
        with patch.object(Path, "exists", side_effect=AssertionError("disk read")), \
                patch.object(Path, "resolve", side_effect=AssertionError("disk read")):
            self.assertEqual(resolve_result_path(RAW), r"C:\fixture\app\saved.cap")
            self.assertEqual(resolve_result_path(r"D:\old\WinBox_python\saved.cap"),
                             r"D:\old\WinBox_python\saved.cap")
            self.assertEqual(portable_result_path(r"C:\fixture\Downloads\a.cap"),
                             r"{USER_DOWNLOADS}\a.cap")

    def test_old_filename_does_not_guess_current_output(self):
        self.assertEqual(resolve_result_path("saved.cap"), "")
        self.assertEqual(resolve_result_path("saved.cap", base=ROOTS["{APP_DIR}"]),
                         r"C:\fixture\app\saved.cap")
        self.assertEqual(portable_result_path(r"D:\external\saved.cap"), "saved.cap")

    def test_unsafe_and_ambiguous_paths_are_unknown(self):
        for value in (r"{APP_DIR}\..\a.cap", r"C:relative.cap", r"\rooted.cap",
                      r"\\?\C:\a.cap", r"C:\a.cap:stream",
                      r"C:\CON.cap", r"C:\a.\b.cap", r"{OTHER}\a.cap", "C:\\bad\x00.cap"):
            with self.subTest(value=value):
                self.assertEqual(resolve_result_path(value), "")

    def test_lan_unc_paths_resolve(self):
        self.assertEqual(resolve_result_path(r"\\server\share\a.cap"), r"\\server\share\a.cap")
        self.assertEqual(resolve_result_path(r"\\server\share"), "")
        self.assertEqual(resolve_result_path(r"\\server\share\a..\b.cap"), "")

    def test_mixed_fields_and_overflow_preserve_unknown_evidence(self):
        self.assertEqual(set(history_paths({"artifact_paths": [RAW], "hc22000_path": CONVERTED})),
                         {RAW, CONVERTED})
        self.assertIn("", bounded_paths([str(i) for i in range(300)]))
        self.assertIn("", history_paths({"artifact_paths": [RAW, None]}))


class MetadataTests(unittest.TestCase):
    def test_response_states_and_deduplication(self):
        with patch(PLATFORM + ".capture_process", return_value=SimpleNamespace(
                returncode=0, stdout=b'["present","missing","unknown"]')) as run:
            result = check_local_files(("a", "b", "c", "a"), Event())
        self.assertEqual([v.state for v in result.values()], ["present", "missing", "unknown"])
        self.assertEqual(run.call_count, 1)
        self.assertLessEqual(run.call_args.kwargs["timeout"], 10)

    def test_permission_offline_timeout_and_bad_protocol_are_unknown(self):
        for failure in (PermissionError(), OSError("offline"), TimeoutError(), InterruptedError(),
                        ValueError("bad output")):
            with self.subTest(failure=type(failure).__name__), \
                    patch(PLATFORM + ".capture_process", side_effect=failure):
                self.assertEqual(check_local_files(("a",), Event())["a"].state, "unknown")
        for output in (b'"missing"', b'["missing","missing"]', b'["invalid"]', b'not json'):
            with patch(PLATFORM + ".capture_process", return_value=SimpleNamespace(returncode=0, stdout=output)):
                self.assertEqual(check_local_files(("a",), Event())["a"].state, "unknown")

    def test_cancel_discards_partial_results(self):
        event = Event()
        def run(*args, **kwargs):
            event.set()
            return SimpleNamespace(returncode=0, stdout=b'["missing"]')
        with patch(PLATFORM + ".capture_process", side_effect=run):
            self.assertEqual(check_local_files(("a",), event)["a"].state, "unknown")

    def test_cancel_before_start_and_empty_inputs_do_not_spawn(self):
        event = Event()
        event.set()
        with patch(PLATFORM + ".capture_process") as run:
            self.assertEqual(check_local_files((), event), {})
            self.assertEqual(check_local_files(("a",), event)["a"].state, "unknown")
            run.assert_not_called()

    def test_real_local_metadata_without_reading_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            existing = Path(directory) / "existing.cap"
            existing.write_bytes(b"local fixture")
            absent = Path(directory) / "absent.cap"
            result = check_local_files((str(existing), str(absent)), Event(), timeout=15)
            self.assertEqual(result[str(existing)].state, "present", result)
            self.assertEqual(result[str(absent)].state, "missing", result)
            self.assertEqual(existing.read_bytes(), b"local fixture")


class ResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = CaptureService()
        self.service.router_signals._try_auto_refresh = Mock()
        self.service._notify_task_result = Mock()
        self.service._maybe_auto_open_dir = Mock()
        self.service.openwrt_backend.snapshot = OpenWrtSessionSnapshot(
            connection_state=OpenWrtConnectionState.CONNECTED,
            access_points=(replace(point(), capture_state=State.CAPTURED),),
            dependencies=tuple(DependencyInfo(k, k, DependencyState.READY) for k in ("scan", "handshake", "sftp")),
        )
        self.service.set_verified_history({AP: {"cap_path": RAW}})
        p = patch(PATHS + ".token_roots", return_value=ROOTS)
        p.start()
        self.addCleanup(p.stop)

    def report(self, states=None, event=None):
        states = states or {RAW: "missing", CONVERTED: "missing"}
        def check(paths, cancel):
            return {path: FilePresence(states.get(ref, "unknown"))
                    for ref in states for path in [resolve_result_path(ref)] if path in paths}
        with patch(POLICY + ".check_local_files", side_effect=check):
            return check_verified_results(*self.service.verified_results.freeze(), event or Event())

    def tearDown(self):
        if self.service._openwrt_workers:
            self.service.task_controller.cancel()
            self.wait_workers()
        self.service.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_single_missing_invalidates_history_artifact_and_ap(self):
        artifact = CaptureArtifact("cap", RAW, bssid=AP, verified=True)
        self.service.openwrt_backend.snapshot = replace(self.service.openwrt_snapshot,
                                                       artifacts=(artifact,), has_verified_result=True)
        self.assertEqual(self.service.verified_results.apply(self.report()), {AP})
        self.assertEqual(self.service.verified_history_snapshot(), {})
        snapshot = self.service.openwrt_snapshot
        self.assertEqual(snapshot.access_points[0].capture_state, State.PENDING)
        self.assertFalse(snapshot.has_verified_result)
        self.assertFalse(snapshot.artifacts[0].verified)
        self.assertEqual(snapshot.artifacts[0].path, RAW)

    def test_multiple_all_missing_invalidates(self):
        self.service.set_verified_history({AP: {"artifact_paths": [RAW, CONVERTED]}})
        self.assertEqual(self.service.verified_results.apply(self.report()), {AP})

    def test_new_result_replaces_missing_status_and_rejects_old_report(self):
        from modules.capture_services.test_result_policy import saved

        report = self.report()
        self.service.verified_results.apply(report)
        self.service._on_openwrt_handshake_succeeded(saved(path=CONVERTED).result)
        self.assertFalse(self.service.verified_results.apply(report))
        current = self.service.openwrt_snapshot.access_points[0]
        self.assertEqual(current.capture_state, State.CAPTURED)
        self.assertEqual(current.result_availability, "present")
        self.assertIn(AP, self.service.verified_history_snapshot())

    def test_remaining_present_or_unknown_preserves_completion(self):
        for state in ("present", "unknown"):
            self.service.set_verified_history({AP: {"artifact_paths": [RAW], "hc22000_path": CONVERTED}})
            self.assertFalse(self.service.verified_results.apply(self.report({RAW: "missing", CONVERTED: state})))
            self.assertIn(AP, self.service.verified_history_snapshot())
            self.assertEqual(self.service.openwrt_snapshot.access_points[0].capture_state, State.CAPTURED)

    def test_old_unresolved_history_is_not_cleared(self):
        self.service.set_verified_history({AP: {"cap_path": "saved.cap"}})
        self.assertFalse(self.service.verified_results.apply(self.report()))
        self.assertIn(AP, self.service.verified_history_snapshot())

    def test_oversized_named_path_remains_unknown_after_normalization(self):
        oversized = "C:\\" + "a\\" * 260 + "saved.cap"
        self.service.set_verified_history({AP: {"cap_path": oversized, "hc22000_path": CONVERTED}})
        history = self.service.verified_history_snapshot()
        self.assertEqual(CaptureSettingsManager._verified_history(history), history)
        with patch(POLICY + ".check_local_files", side_effect=lambda paths, event:
                   {path: FilePresence("missing") for path in paths}):
            report = check_verified_results(*self.service.verified_results.freeze(), Event())
        self.assertEqual(report.targets[AP], "unknown")
        self.assertFalse(self.service.verified_results.apply(report))
        self.assertIn(AP, self.service.verified_history_snapshot())

    def test_unrelated_history_and_unverified_artifacts_are_untouched(self):
        self.service.set_verified_history({AP: {"cap_path": RAW}, point(2).bssid: {"cap_path": "old.cap"}})
        artifact = CaptureArtifact("unknown", CONVERTED, bssid=AP, verified=False)
        self.service.openwrt_backend.snapshot = replace(self.service.openwrt_snapshot, artifacts=(artifact,))
        self.service.verified_results.apply(self.report())
        self.assertEqual(set(self.service.verified_history_snapshot()), {point(2).bssid})
        self.assertEqual(self.service.openwrt_snapshot.artifacts, (artifact,))

    def test_cancel_after_report_even_after_idle_does_not_apply(self):
        event = self.service.task_controller.begin("wifi_scan", "audit")
        report = self.report(event=event)
        self.service.task_controller.cancel()
        self.service.task_controller.finish()
        self.assertFalse(self.service.verified_results.apply(report))
        self.assertIn(AP, self.service.verified_history_snapshot())

    def test_shutdown_and_changed_session_reject_report(self):
        report = self.report()
        self.service._shutting_down = True
        self.assertFalse(self.service.verified_results.apply(report))
        self.service._shutting_down = False
        self.service.openwrt_backend.snapshot = replace(self.service.openwrt_snapshot, session_id="next")
        self.assertFalse(self.service.verified_results.apply(report))
        self.assertIn(AP, self.service.verified_history_snapshot())

    def test_new_history_and_new_artifact_reject_stale_report(self):
        report = self.report()
        self.service.record_verified_result(AP, "fixture", CONVERTED, "")
        self.assertFalse(self.service.verified_results.apply(report))
        report = self.report()
        self.service.openwrt_backend.snapshot = replace(self.service.openwrt_snapshot,
            artifacts=(CaptureArtifact("cap", "new.cap", bssid=AP, verified=True),))
        self.assertFalse(self.service.verified_results.apply(report))
        self.assertIn(AP, self.service.verified_history_snapshot())

    def test_manual_clear_never_revived_by_present_artifact_or_rescan(self):
        self.service.openwrt_backend.snapshot = replace(self.service.openwrt_snapshot,
            artifacts=(CaptureArtifact("cap", RAW, bssid=AP, verified=True),))
        report = self.report({RAW: "present"})
        self.assertTrue(self.service.clear_verified_result(AP))
        self.service.verified_results.apply(report)
        self.service.verified_results.apply(self.report({RAW: "present"}))
        self.service._on_openwrt_scan_succeeded(WifiScanResult((point(),), ""))
        self.assertFalse(self.service.verified_history_snapshot())
        self.assertEqual(self.service.openwrt_snapshot.access_points[0].capture_state, State.PENDING)

    def test_bulk_clear_keeps_session_completion_then_missing_invalidates(self):
        self.service.openwrt_backend.snapshot = replace(self.service.openwrt_snapshot,
            artifacts=(CaptureArtifact("cap", RAW, bssid=AP, verified=True),))
        self.service.clear_verified_history()
        self.assertEqual(self.service.openwrt_snapshot.access_points[0].capture_state, State.CAPTURED)
        self.service.verified_results.apply(self.report())
        self.assertEqual(self.service.openwrt_snapshot.access_points[0].capture_state, State.PENDING)

    def test_path_sources_and_cleaning_are_persistently_identical(self):
        self.service.set_verified_history({})
        self.service._stash_result_prefs({"resolved_output_dir": ROOTS["{APP_DIR}"]})
        self.service.record_verified_result(AP, "fixture", "saved.cap", "")
        self.service.record_verified_result(AP, "fixture", "", r"C:\fixture\app\saved.22000")
        history = self.service.verified_history_snapshot()
        self.assertEqual(set(history[AP]["artifact_paths"]), {RAW, CONVERTED})
        self.assertNotIn("C:", json.dumps(history))
        self.assertEqual(CaptureSettingsManager._verified_history(history), history)

    def test_persistence_without_page_and_initial_replay_do_not_restore_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = CaptureSettingsManager(Path(directory) / "settings.json")
            manager.save({"openwrt": {"verified_bssids": self.service.verified_history_snapshot(), "scan_seconds": 37}})
            old = manager.load()["openwrt"]["verified_bssids"]
            self.service.verified_results.configure_store(manager)
            self.service.verified_results.apply(self.report())
            self.assertEqual(manager.load()["openwrt"]["verified_bssids"], {})
            self.assertEqual(manager.load()["openwrt"]["scan_seconds"], 37)
            self.service.set_verified_history(old, initial_only=True)
            self.assertEqual(self.service.verified_history_snapshot(), {})
            replay = CaptureService()
            replay.set_verified_history(manager.load()["openwrt"]["verified_bssids"])
            self.assertEqual(replay.verified_history_snapshot(), {})
            replay.deleteLater()

    def wait_workers(self):
        deadline = time.monotonic() + 5
        while self.service._openwrt_workers and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertFalse(self.service._openwrt_workers)

    def test_scan_real_worker_invalidates_before_incremental_and_final_replay(self):
        threads = []
        def check(paths, event):
            threads.append(get_ident())
            return {path: FilePresence("missing") for path in paths}
        def scan(session, options, event, progress, message):
            progress(WifiScanUpdate(1, 5, (point(),)))
            return WifiScanResult((point(),), "")
        with patch(POLICY + ".check_local_files", side_effect=check), \
                patch.object(self.service.openwrt_backend, "scan_wifi", side_effect=scan):
            self.assertTrue(self.service.scan_openwrt_wifi_async({}))
            self.wait_workers()
        self.assertNotEqual(threads, [get_ident()])
        self.assertFalse(self.service.verified_history_snapshot())
        self.assertEqual(self.service.openwrt_snapshot.access_points[0].result_availability, "missing")

    def test_auto_real_worker_missing_enters_queue_unknown_remains_skipped(self):
        for state in ("unknown", "missing"):
            self.service.set_verified_history({AP: {"cap_path": RAW}})
            with patch(POLICY + ".check_local_files", side_effect=lambda paths, event:
                       {path: FilePresence(state) for path in paths}), \
                    patch("modules.capture_services.auto_handshake_service.get_connected_wifi_band", return_value=("", "", 0)), \
                    patch.object(self.service.openwrt_backend, "scan_wifi", return_value=WifiScanResult((point(),), "")), \
                    patch.object(self.service.openwrt_backend, "capture_handshakes_passive",
                                 return_value=HandshakeBatchResult(False, ())) as capture:
                request = self.service.auto_handshake.prepare({"output_dir": "{APP_DIR}"})
                self.assertTrue(self.service.auto_handshake.start(request))
                self.wait_workers()
                self.assertEqual(capture.call_count, int(state == "missing"))
                if state == "missing":
                    self.assertEqual(capture.call_args.args[2][0].bssid, AP)
                    self.assertEqual(self.service.openwrt_snapshot.access_points[0].result_availability, "missing")


if __name__ == "__main__":
    unittest.main()
