"""Offline event-driven checks for capture/processing overlap and admission."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import Mock, patch
from types import SimpleNamespace

REAL_MKDIR = Path.mkdir

from . import test_handshake_batch_contract as fixture
from .test_auto_handshake import point
from .test_result_policy import pcap, packet
from .handshake_processing import DeferredHandshake, HandshakeProcessingQueue
from .openwrt.handshake_capture import DownloadedHandshake, OpenWrtHandshakeCapture
from .openwrt.capture_capacity import target_capacity, bounded_groups, read_target_capacity
from .openwrt.command_runner import RemoteCommandResult


class PipelineTests(unittest.TestCase):
    setUp = fixture.BatchContractTests.setUp
    run_batch = fixture.BatchContractTests.run_batch

    def test_processing_overlaps_next_capture_and_finishes_before_cleanup(self):
        started, second_capture = Event(), Event()
        coordinator = get_ident()
        thread_ids, order = [], []
        def capture(*args, **kwargs):
            target = args[4]
            if target.bssid == point().bssid:
                def finish():
                    thread_ids.append(get_ident())
                    started.set()
                    if not second_capture.wait(3):
                        raise RuntimeError("Next capture did not overlap.")
                    order.append("processed")
                    return ((fixture.saved(), False),)
                return DeferredHandshake(finish)
            self.assertTrue(started.wait(3))
            order.append("next_capture")
            second_capture.set()
            return DeferredHandshake(lambda: ((fixture.saved(2), False),))
        self.backend._capture_single_handshake.side_effect = capture
        self.backend._finish_capture_task.side_effect = lambda *a: order.append("cleanup")
        callbacks = []
        result = self.run_batch(target_callback=lambda entry: callbacks.append(get_ident()))
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(result.results), 2)
        self.assertEqual(order, ["next_capture", "processed", "cleanup"])
        self.assertNotEqual(thread_ids, [coordinator])
        self.assertEqual(callbacks, [coordinator, coordinator])

    def test_cancel_next_capture_drains_downloaded_result(self):
        started, release = Event(), Event()
        from .backends.openwrt_backend import _BatchInterrupted
        def capture(*args, **kwargs):
            if args[4].bssid == point().bssid:
                def finish():
                    started.set()
                    if not release.wait(3): raise RuntimeError("Missing cancellation.")
                    return ((fixture.saved(), False),)
                return DeferredHandshake(finish)
            self.assertTrue(started.wait(3))
            self.event.set()
            release.set()
            raise _BatchInterrupted("cancelled")
        self.backend._capture_single_handshake.side_effect = capture
        result = self.run_batch((point(), point(2), point(3)))
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.results, (fixture.saved(),))
        self.assertEqual(self.backend._capture_single_handshake.call_count, 2)
        self.backend._finish_capture_task.assert_called_once()

    def test_processing_exception_is_reported_and_other_group_survives(self):
        def fail(): raise ValueError("bad local capture")
        self.backend._capture_single_handshake.side_effect = [
            DeferredHandshake(fail),
            DeferredHandshake(lambda: ((fixture.saved(2), False),))]
        result = self.run_batch()
        self.assertEqual(result.results[0].error_code, "processing_failed")
        self.assertEqual(result.results[1], fixture.saved(2))

    def test_capacity_backpressure_does_not_submit_unbounded_work(self):
        release, started = Event(), Event()
        queue = HandshakeProcessingQueue()
        def finish():
            started.set()
            if not release.wait(3): raise RuntimeError("Missing release.")
            return ((fixture.saved(), False),)
        try:
            queue.submit((point(),), DeferredHandshake(finish))
            self.assertTrue(started.wait(3))
            queue.submit((point(),), DeferredHandshake(finish))
            self.assertTrue(queue.full)
            with self.assertRaises(RuntimeError):
                queue.submit((point(),), DeferredHandshake(finish))
            self.assertIsNone(queue.pop())
            release.set()
            self.assertEqual(queue.pop(wait=True)[1][0][0], fixture.saved())
            self.assertFalse(queue.full)
            queue.pop(wait=True)
        finally:
            release.set()
            queue.close()

    def test_real_backend_handoff_restores_radio_before_local_save(self):
        from .backends.openwrt_backend import OpenWrtCaptureBackend
        backend = self.backend
        backend._capture_single_handshake = OpenWrtCaptureBackend._capture_single_handshake.__get__(backend)
        backend._ensure_remote_tmp = Mock()
        backend._find_scan_radio = Mock(return_value="phy0")
        backend._maybe_takeover = Mock(return_value=None)
        backend.radio_session = Mock()
        restored = []
        backend._restore_task_wireless = Mock(side_effect=lambda *a: restored.append(True) or [])
        with tempfile.TemporaryDirectory() as folder, patch.object(Path, "mkdir", REAL_MKDIR):
            root = Path(folder)
            source = root/"source.cap"
            source.write_bytes(pcap(packet(1), packet(2)))
            workspace = SimpleNamespace(local_dir=root, remote_dir="/tmp/owned")
            backend.handshake_capture = Mock()
            backend.handshake_capture.capture_passive.return_value = DownloadedHandshake(
                source, (point(),), (), 0, False)
            progress = Mock()
            job = backend._capture_single_handshake(workspace, "session",
                {"generate_22000": True}, root/"output", point(), 0, 1, 1,
                self.event, progress, defer_processing=True)
            self.assertEqual(restored, [True])
            self.assertTrue(source.is_file())
            self.assertTrue(backend.handshake_capture.capture_passive.call_args.kwargs["defer_analysis"])
            entries = job.finish()
            entry, retry = entries[0]
            self.assertFalse(entry.error)
            self.assertFalse(retry)
            self.assertEqual(entry.result.verdict, "m1m2")
            self.assertTrue(Path(entry.result.cap_path).is_file())
            self.assertTrue(Path(entry.result.hc22000_path).is_file())
            self.assertTrue(Path(entry.result.hccapx_path).is_file())
            self.assertFalse(source.exists())
            progress.assert_not_called()

    def test_one_save_failure_keeps_other_target_result(self):
        from .backends.openwrt_backend import OpenWrtCaptureBackend
        backend = self.backend
        backend._capture_single_handshake = OpenWrtCaptureBackend._capture_single_handshake.__get__(backend)
        backend._ensure_remote_tmp = Mock()
        backend._find_scan_radio = Mock(return_value="phy0")
        backend._maybe_takeover = Mock(return_value=None)
        backend.radio_session = Mock()
        backend._restore_task_wireless = Mock(return_value=[])
        backend.handshake_capture = Mock()
        backend.handshake_capture.capture_passive.return_value = ("first", "second")
        backend._save_handshake_entry = Mock(side_effect=[(fixture.saved(), False), OSError("disk full")])
        job = backend._capture_single_handshake(Mock(), "session", {}, ".",
            point(), 0, 2, 1, self.event, None, group_targets=(point(), point(2)), defer_processing=True)
        entries = job.finish()
        self.assertEqual(entries[0], (fixture.saved(), False))
        self.assertEqual(entries[1][0].error_code, "processing_failed")


class CapacityTests(unittest.TestCase):
    def values(self, **changes):
        return dict(dict(tmp_kb=128*1024, mem_kb=256*1024, load=0.1, cpus=4), **changes)

    def test_resource_thresholds_and_unknown_values(self):
        self.assertEqual(target_capacity(self.values()), 8)
        for change, expected in [
            ({"tmp_kb": 59*1024}, 4), ({"tmp_kb": 31*1024}, 1),
            ({"mem_kb": 100*1024}, 4), ({"mem_kb": 63*1024}, 1),
            ({"load": 3}, 4), ({"load": 4}, 1),
            ({"load": "nan"}, 1), ({"load": "inf"}, 1), ({"cpus": 0}, 1)]:
            self.assertEqual(target_capacity(self.values(**change)), expected, change)
        self.assertEqual(target_capacity({}), 1)

    def test_each_group_rechecks_capacity_preserving_scope_and_order(self):
        targets = tuple(point(i) for i in range(1, 21))
        limits = iter((8, 4, 1, 8))
        groups = tuple(bounded_groups((targets,), lambda: next(limits)))
        self.assertEqual([len(g) for g in groups], [8, 4, 1, 7])
        self.assertEqual(sum(groups, ()), targets)
        capacity = Mock(return_value=8)
        self.assertEqual(tuple(bounded_groups(((point(),),), capacity)), ((point(),),))
        capacity.assert_not_called()

    def test_probe_failure_unknown_and_timeout_do_not_expand_admission(self):
        runner = Mock()
        runner.run.return_value = RemoteCommandResult("capture_capacity", 1)
        self.assertEqual(read_target_capacity(runner), 1)
        runner.run.return_value = RemoteCommandResult("capture_capacity", 0, stdout="bad")
        self.assertEqual(read_target_capacity(runner), 1)
        runner.run.return_value = RemoteCommandResult("capture_capacity", 0,
            stdout="tmp_kb=100000\nmem_kb=200000\nload=0.1\ncpus=4")
        self.assertEqual(read_target_capacity(runner), 8)
        runner.run.return_value = RemoteCommandResult("capture_capacity", -1, timed_out=True)
        with self.assertRaises(TimeoutError):
            read_target_capacity(runner)


class ArtifactTests(unittest.TestCase):
    def test_download_returns_before_analysis_and_releases_router_data(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = SimpleNamespace(local_dir=Path(folder), remote_dir="/tmp/owned")
            runner, processes, manager = Mock(), Mock(), Mock()
            runner.run.return_value = RemoteCommandResult("fixture", 0)
            manager.download_atomic.side_effect = lambda r,l,e: Path(l).write_bytes(pcap(packet(1),packet(2)))
            capture = OpenWrtHandshakeCapture(runner, processes)
            capture._verify_tuned_channel = Mock()
            with patch("modules.capture_services.openwrt.handshake_capture.time.monotonic", side_effect=[0,6]), patch(
                    "modules.capture_services.openwrt.handshake_capture.analyze_handshake_cap") as analyze:
                job = capture.capture_passive(workspace, "wbmon", "session", point(), 5, manager,
                                              defer_analysis=True)
                analyze.assert_not_called()
            processes.stop.assert_called_once()
            self.assertIsInstance(job, DownloadedHandshake)
            self.assertEqual(runner.run.call_args.args[0], "release_downloaded_handshake")
            self.assertEqual(job.analyze().verdict, "m1m2")
            job.release()
            self.assertFalse(tuple(Path(folder).iterdir()))

    def test_shared_auxiliary_can_be_saved_for_each_target_independently(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, auxiliary = root/"owned.cap", root/"assist.pcapng"
            source.write_bytes(pcap())
            auxiliary.write_bytes(b"fixture")
            targets = (point(), point(2))
            job = DownloadedHandshake(source, targets, tuple((p.bssid, auxiliary) for p in targets), 0, True)
            # Use actual valid auxiliary bytes with each target's BSSID.
            from .openwrt.result_converter import analyze_handshake_cap as real_analyze
            complete, pairs = real_analyze(self._write_fixture(root))
            def analyze(path, key):
                return (complete, pairs) if Path(path) == auxiliary else (
                    SimpleNamespace(status="none", detail="empty", content_complete=True), ())
            with patch("modules.capture_services.openwrt.handshake_capture.analyze_handshake_cap", side_effect=analyze):
                results = job.analyze()
            self.assertNotEqual(results[0].cap_path, results[1].cap_path)
            Path(results[0].cap_path).unlink()
            self.assertTrue(Path(results[1].cap_path).is_file())
            job.release()

    def _write_fixture(self, root):
        path = root/"fixture.cap"
        path.write_bytes(pcap(packet(1),packet(2)))
        return path


class RemovedAutomaticCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_service_and_ui_have_only_manual_capture(self):
        from .capture_service import CaptureService
        from modules.main_pages.packet_capture.openwrt.capture_tool_panel import CaptureToolPanel
        from modules.main_pages.packet_capture.openwrt.capture_settings_page import CaptureSettingsPage
        service = CaptureService()
        panel = CaptureToolPanel({})
        settings = CaptureSettingsPage(service, {})
        try:
            self.assertFalse(hasattr(service, "auto_handshake"))
            self.assertFalse(hasattr(panel, "auto_handshake_button"))
            self.assertFalse(hasattr(settings, "auto_parallel_radios"))
            self.assertNotIn("auto_parallel_radios", settings.collect_settings())
            panel.set_action_availability(True, False, {"handshake": True})
            self.assertTrue(panel.handshake_button.isEnabled())
            self.assertEqual(panel.handshake_button.property("captureAction"), "handshake")
        finally:
            panel.deleteLater()
            settings.deleteLater()
