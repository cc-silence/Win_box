"""完成/无进展策略定向回归：合成包、假时钟与远端 mock，不执行无线操作。"""

import os
import struct
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path, PurePosixPath
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from modules.capture_services.auto_handshake import AutoHandshakeRequest, prepare_auto_scan
from modules.capture_services.backends.openwrt_backend import HandshakeBatchResult, OpenWrtCaptureBackend
from modules.capture_services.openwrt.models import AccessPointCaptureState, CaptureCleanupError
from modules.capture_services.openwrt.pmkid_capture import OpenWrtPmkidCapture, PmkidCaptureResult
from modules.capture_services.openwrt.handshake_capture import OpenWrtHandshakeCapture
from modules.capture_services.openwrt.result_converter import (
    _PairFrames, analyze_handshake_cap, convertible_pairs,
    handshake_content_fingerprint, write_22000,
)
from modules.capture_services.openwrt.wifi_scanner import WifiScanResult, WifiScanUpdate
from modules.capture_services.test_auto_handshake import point
from modules.capture_services import test_handshake_batch_contract as fixtures
from modules.capture_services.test_handshake_batch_contract import saved

BACKEND = "modules.capture_services.backends.openwrt_backend"
PMKID = "modules.capture_services.openwrt.pmkid_capture"


def packet(kind, nonce=1, replay=1):
    """生成一条目标 EAPOL-Key 合成帧，仅用于结构判断。"""
    ap, sta = bytes.fromhex("020000000001"), bytes.fromhex("020000000002")
    header = struct.pack("<HH", 0x0208 if kind == 1 else 0x0108, 0)
    header += (sta + ap if kind == 1 else ap + sta) + ap + bytes(2)
    key = bytearray(95)
    key[0] = 2
    key[1:3] = (0x008A if kind == 1 else 0x010A).to_bytes(2, "big")
    key[5:13] = replay.to_bytes(8, "big")
    key[13:45] = bytes([nonce]) * 32
    if kind == 2:
        key[77:93] = bytes([3]) * 16
    return header + bytes.fromhex("aaaa03000000888e") + b"\x02\x03\x00\x5f" + key


def pcap(*frames):
    """封装裸 802.11 classic pcap，时间戳不参与进展判断。"""
    return struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 105) + b"".join(
        struct.pack("<IIII", index, 0, len(frame), len(frame)) + frame
        for index, frame in enumerate(frames)
    )


def pcapng(*frames):
    """封装一个接口的 pcapng，供尾部不完整时的真实解析回归。"""
    def block(kind, body):
        body += bytes((-len(body)) % 4)
        size = len(body) + 12
        return struct.pack("<II", kind, size) + body + struct.pack("<I", size)

    return (block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
            + block(1, struct.pack("<HHI", 105, 0, 65535))
            + b"".join(block(6, struct.pack("<IIIII", 0, 0, index, len(frame), len(frame)) + frame)
                       for index, frame in enumerate(frames)))


class ContentPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "sample.cap"

    def analyze(self, blob, **kwargs):
        self.path.write_bytes(blob)
        return analyze_handshake_cap(self.path, **kwargs)

    def test_retransmissions_and_unrelated_growth_do_not_change_fingerprint(self):
        first = self.analyze(pcap(packet(1)))
        repeated = self.analyze(pcap(packet(1), bytes(32), packet(1)))
        changed = self.analyze(pcap(packet(1, nonce=2)))
        self.assertEqual(first[0].status, "partial")
        self.assertEqual(handshake_content_fingerprint(*first), handshake_content_fingerprint(*repeated))
        self.assertNotEqual(handshake_content_fingerprint(*first), handshake_content_fingerprint(*changed))

    def test_none_is_comparable_unknown_is_not(self):
        empty = self.analyze(pcap(bytes(32)))
        self.assertEqual(empty[0].status, "none")
        self.assertTrue(handshake_content_fingerprint(*empty))
        unknown = self.analyze(b"invalid")
        self.assertEqual(handshake_content_fingerprint(*unknown), "")

    def test_partial_truncation_cannot_prove_no_progress(self):
        blob = pcap(packet(1), packet(2))
        for truncated in (blob[:-5], blob + b"tail"):
            analysis, pairs = self.analyze(truncated, max_bytes=len(pcap(packet(1))) + 8)
            self.assertEqual(analysis.status, "unknown")
            self.assertEqual(handshake_content_fingerprint(analysis, pairs), "")

    def test_truncated_tail_does_not_stop_retry_or_prove_no_progress(self):
        for suffix in (b"12345678", struct.pack("<IIII", 0, 0, 200, 200)):
            analysis, pairs = self.analyze(pcap(bytes(32)) + suffix)
            self.assertEqual(analysis.status, "none")
            self.assertFalse(analysis.content_complete)
            self.assertEqual(handshake_content_fingerprint(analysis, pairs), "")
        analysis, pairs = self.analyze(pcap(packet(1)) + b"tail")
        self.assertEqual(analysis.status, "partial")
        self.assertFalse(analysis.content_complete)

    def test_completion_and_conversion_agree_on_real_content(self):
        analysis, pairs = self.analyze(pcap(packet(1), packet(2, nonce=2)))
        self.assertEqual(analysis.status, "m1m2")
        self.assertEqual(set(convertible_pairs(pairs).values()), {analysis.status})
        output = Path(self.tmp.name) / "sample.22000"
        write_22000(self.path, "fixture", analysis.ap, output)
        self.assertTrue(output.read_text(encoding="ascii").startswith("WPA*02*"))

    def test_pmkid_boolean_without_frame_is_not_completion(self):
        self.assertEqual(convertible_pairs({("AP", "STA"): _PairFrames(pmkid=True)}), {})

    def test_pcapng_incomplete_tail_keeps_proven_completion_only(self):
        for suffix in (b"tail", struct.pack("<II", 6, 100) + bytes(8)):
            with self.subTest(suffix=suffix):
                analysis, pairs = self.analyze(pcapng(packet(1), packet(2)) + suffix)
                self.assertEqual(analysis.status, "m1m2")
                self.assertEqual(len(convertible_pairs(pairs)), 1)
                unknown = self.analyze(pcapng(packet(1)) + suffix)
                self.assertEqual(unknown[0].status, "partial")
                self.assertFalse(unknown[0].content_complete)
                self.assertEqual(handshake_content_fingerprint(*unknown), "")

    def test_pmkid_completion_does_not_depend_on_conversion_or_known_ssid(self):
        self.analyze(pcap(packet(1), packet(2, nonce=2)))
        backend = OpenWrtCaptureBackend()
        for enabled in (True, False):
            result = backend._analyze_pmkid_result(
                PmkidCaptureResult(str(self.path)), str(self.path), self.tmp.name,
                {"generate_22000": enabled},
            )
            self.assertEqual(result.completed_bssids, ("02:00:00:00:00:01",))
            self.assertEqual(result.hc22000_files, ())
            self.assertTrue(self.path.is_file())

    def test_real_pmkid_content_survives_conversion_failure(self):
        frame = bytearray(packet(1))
        kde = bytes.fromhex("dd14000fac04") + bytes(range(1, 17))
        frame[34:36] = (95 + len(kde)).to_bytes(2, "big")
        frame[-2:] = len(kde).to_bytes(2, "big")
        frame.extend(kde)
        analysis, pairs = self.analyze(pcapng(frame))
        self.assertEqual(analysis.status, "pmkid")
        self.assertEqual(set(convertible_pairs(pairs).values()), {"pmkid"})
        converted = Path(self.tmp.name) / "pmkid.22000"
        write_22000(self.path, "fixture", point().bssid, converted)
        fields = converted.read_text(encoding="ascii").strip().split("*")
        self.assertEqual(fields[:3], ["WPA", "01", bytes(range(1, 17)).hex()])
        backend = OpenWrtCaptureBackend()
        backend.set_access_points((point(),))
        with patch(BACKEND + ".write_22000", side_effect=OSError("disk full")):
            result = backend._analyze_pmkid_result(PmkidCaptureResult(str(self.path)),
                                                  str(self.path), self.tmp.name, {})
        self.assertEqual(result.completed_bssids, (point().bssid,))
        self.assertIn("disk full", result.hc22000_note)
        self.assertTrue(self.path.is_file())

    def test_pmkid_filter_limits_completion_and_conversion_to_selected_ap(self):
        frames = (packet(1), packet(2, nonce=2))
        other_ap = "02:00:00:00:00:03"
        other = tuple(value.replace(bytes.fromhex("020000000001"), bytes.fromhex("020000000003"))
                      for value in frames)
        self.analyze(pcapng(*frames, *other))
        backend = OpenWrtCaptureBackend()
        backend.set_access_points((point(), replace(point(), bssid=other_ap, ssid="outside")))
        result = backend._analyze_pmkid_result(
            PmkidCaptureResult(str(self.path), (point().bssid,)), str(self.path), self.tmp.name, {},
        )
        self.assertEqual(result.completed_bssids, (point().bssid,))
        self.assertEqual(result.convertible_count, 1)
        self.assertEqual(len(result.hc22000_files), 1)
        converted = Path(result.hc22000_files[0][2]).read_text("ascii")
        self.assertNotIn(other_ap.replace(":", ""), converted)
        self.assertTrue(self.path.is_file())

    def test_pmkid_outside_only_content_never_completes_selected_ap(self):
        self.analyze(pcapng(packet(1), packet(2, nonce=2)))
        backend = OpenWrtCaptureBackend()
        result = backend._analyze_pmkid_result(
            PmkidCaptureResult(str(self.path), ("02:00:00:00:00:03",)),
            str(self.path), self.tmp.name, {},
        )
        self.assertEqual(result.verdict, "none")
        self.assertEqual(result.completed_bssids, ())
        self.assertEqual(result.hc22000_files, ())
        self.assertEqual(result.convertible_count, 0)
        self.assertTrue(self.path.is_file())

    def test_other_kde_or_embedded_pmkid_prefix_is_not_completion(self):
        real_kde = bytes.fromhex("dd14000fac04") + bytes(range(1, 17))
        for kde in (bytes.fromhex("dd14000fac01") + bytes(range(1, 17)),
                    bytes([1, len(real_kde)]) + real_kde):
            frame = bytearray(packet(1))
            frame[34:36] = (95 + len(kde)).to_bytes(2, "big")
            frame[-2:] = len(kde).to_bytes(2, "big")
            frame.extend(kde)
            analysis, pairs = self.analyze(pcapng(frame))
            self.assertEqual(analysis.status, "partial")
            self.assertEqual(convertible_pairs(pairs), {})

    def test_pmkid_multiple_clients_only_convert_ap_once(self):
        backend = OpenWrtCaptureBackend()
        backend.set_access_points((point(),))
        ap = point().bssid
        with patch(BACKEND + ".analyze_handshake_cap", return_value=(None, {})), patch(
            BACKEND + ".convertible_pairs", return_value={(ap, "STA1"): "m1m2", (ap, "STA2"): "m1m2"}
        ), patch(BACKEND + ".write_22000") as writer:
            result = backend._analyze_pmkid_result(PmkidCaptureResult("in"), "out", self.tmp.name, {})
        writer.assert_called_once()
        self.assertEqual(result.completed_bssids, (ap,))
        self.assertEqual(len(result.hc22000_files), 1)

    def test_real_handshake_executor_honors_full_timeout_and_returns_evidence(self):
        runner, process, manager = Mock(), Mock(), Mock()
        runner.run.return_value.exit_code = 0
        runner.run.return_value.cancelled = False
        runner.run.return_value.timed_out = False
        process.is_running.return_value = True
        capture = OpenWrtHandshakeCapture(runner, process)
        capture._verify_tuned_channel = Mock()
        workspace = SimpleNamespace(remote_dir="/fixture", local_dir=Path(self.tmp.name))
        manager.download_atomic.side_effect = lambda remote, local, event: local.write_bytes(pcap(packet(1)))
        now = [0.0]
        clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
        with patch("modules.capture_services.openwrt.handshake_capture.time", clock):
            result = capture.capture_passive(workspace, "mock", "s", point(), 17, manager, Event())
        self.assertEqual(now[0], 17)
        self.assertEqual(result.verdict, "partial")
        self.assertTrue(result.content_fingerprint)
        process.stop.assert_called_once()

    def test_live_pmkid_completion_requires_every_selected_ap_and_propagates_transport_error(self):
        capture = OpenWrtPmkidCapture(Mock(), Mock())
        capture._remote_file_size = Mock(return_value=100)
        workspace = SimpleNamespace(local_dir=Path(self.tmp.name))
        manager = Mock()
        manager.download_atomic.side_effect = lambda remote, local, event: local.write_bytes(pcap(packet(1), packet(2)))
        ap = point().bssid
        self.assertTrue(capture._all_filtered_done(workspace, manager, "remote", (ap,), Event()))
        self.assertFalse(capture._all_filtered_done(workspace, manager, "remote", (ap, point(3).bssid), Event()))
        manager.download_atomic.side_effect = RuntimeError("transport failed")
        with self.assertRaisesRegex(RuntimeError, "transport failed"):
            capture._all_filtered_done(workspace, manager, "remote", (ap,), Event())
        manager.reset_mock()
        capture._remote_file_size.return_value = None
        self.assertFalse(capture._all_filtered_done(workspace, manager, "remote", (ap,), Event()))
        manager.download_atomic.assert_not_called()


class BatchPolicyTests(unittest.TestCase):
    setUp = fixtures.BatchContractTests.setUp
    run_batch = fixtures.BatchContractTests.run_batch

    def entry(self, fingerprint, verdict="partial"):
        entry = saved(verdict=verdict, path="")
        return replace(entry, result=replace(entry.result, content_fingerprint=fingerprint))

    def test_identical_content_ends_infinite_after_two_full_attempts(self):
        self.options["handshake_rounds_infinite"] = True
        self.backend._capture_single_handshake.return_value = self.entry("same"), True
        result = self.run_batch((point(),))
        self.assertEqual(self.backend._capture_single_handshake.call_count, 2)
        self.assertEqual(result.results[0].stop_reason, "no_progress")
        self.assertEqual(result.status, "completed")
        self.backend._finish_capture_task.assert_called_once()

    def test_changed_content_keeps_next_round_and_completed_stops(self):
        self.options["handshake_rounds_infinite"] = True
        self.backend._capture_single_handshake.side_effect = [
            (self.entry("one"), True), (self.entry("two"), True), (saved(), True),
        ]
        result = self.run_batch((point(),))
        self.assertEqual(self.backend._capture_single_handshake.call_count, 3)
        self.assertEqual(result.results[0].result.verdict, "m1m2")

    def test_finite_round_limit_still_applies(self):
        self.options["handshake_rounds"] = 1
        self.backend._capture_single_handshake.return_value = self.entry("same"), True
        self.run_batch((point(),))
        self.backend._capture_single_handshake.assert_called_once()

    def test_completed_target_is_skipped_while_other_target_retries(self):
        self.options["handshake_rounds"] = 3
        second = replace(self.entry("same"), target=point(2))
        self.backend._capture_single_handshake.side_effect = [
            (saved(), False), (second, True), (second, True),
        ]
        result = self.run_batch()
        attempted = [call.args[4].bssid for call in self.backend._capture_single_handshake.call_args_list]
        self.assertEqual(attempted, [point().bssid, point(2).bssid, point(2).bssid])
        self.assertEqual(result.results[0].result.verdict, "m1m2")
        self.assertEqual(result.results[1].stop_reason, "no_progress")

    def test_unknown_round_breaks_consecutive_no_progress_evidence(self):
        self.options["handshake_rounds"] = 3
        self.backend._capture_single_handshake.side_effect = [
            (self.entry("same"), True), (saved(verdict="unknown"), True), (self.entry("same"), True),
        ]
        result = self.run_batch((point(),))
        self.assertEqual(result.results[0].stop_reason, "")
        self.assertEqual(self.backend._capture_single_handshake.call_count, 3)

    def test_strip_useless_unknown_decides_retention(self):
        from modules.capture_services.backends.openwrt_backend import _strip_useless_unknown
        from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult
        empty = HandshakeCaptureResult("x.cap", "b", "s", "unknown", "detail")
        stripped = _strip_useless_unknown(empty)
        self.assertEqual(stripped.cap_path, "")
        self.assertTrue(stripped.verdict_detail.endswith("未保留文件。"))
        kept = replace(empty, has_usable_frames=True, cap_path="x.cap")
        self.assertIs(_strip_useless_unknown(kept), kept)
        good = replace(empty, verdict="m1m2", cap_path="x.cap")
        self.assertIs(_strip_useless_unknown(good), good)

    def test_incomplete_tail_continues_infinite_rounds(self):
        self.options["handshake_rounds_infinite"] = True
        empty = saved(verdict="none")
        empty = replace(empty, result=replace(empty.result, content_fingerprint="", cap_path=""))
        self.backend._capture_single_handshake.side_effect = [(empty, True), (saved(verdict="m1m2"), False)]
        result = self.run_batch((point(),))
        self.assertEqual(self.backend._capture_single_handshake.call_count, 2)
        self.assertEqual(result.results[0].result.verdict, "m1m2")

    def test_unknown_infinite_reports_auto_review_without_manual_check(self):
        self.options["handshake_rounds_infinite"] = True
        self.backend._capture_single_handshake.return_value = saved(verdict="unknown"), True
        result = self.run_batch((point(),))
        detail = result.results[0].result.verdict_detail
        self.assertIn("未保留文件", detail)
        self.assertNotIn("请检查原始文件", detail)
        usable = saved(verdict="unknown")
        usable = replace(usable, result=replace(usable.result, has_usable_frames=True))
        self.backend._capture_single_handshake.return_value = usable, True
        result = self.run_batch((point(),))
        detail = result.results[0].result.verdict_detail
        self.assertIn("已保留", detail)
        self.assertNotIn("请检查原始文件", detail)

    def test_unknown_infinite_ends_without_claiming_no_progress(self):
        self.options["handshake_rounds_infinite"] = True
        self.backend._capture_single_handshake.return_value = saved(verdict="unknown"), True
        result = self.run_batch((point(),))
        self.backend._capture_single_handshake.assert_called_once()
        self.assertEqual(result.results[0].stop_reason, "unknown")
        self.assertEqual(result.results[0].result.cap_path, "saved.cap")

    def test_failed_target_never_retries_and_keeps_failure_site(self):
        self.options["handshake_rounds_infinite"] = True
        entry = replace(saved(), result=None, error="disk full", error_code="save_failed")
        self.backend._capture_single_handshake.return_value = entry, True
        self.run_batch((point(),))
        self.backend._capture_single_handshake.assert_called_once()
        self.assertIsInstance(self.backend._finish_capture_task.call_args.args[1], RuntimeError)

    def test_duplicate_identity_deduplicates_but_explicit_captured_target_runs(self):
        target = replace(point(), capture_state=AccessPointCaptureState.CAPTURED)
        self.run_batch((target, replace(target, bssid=target.bssid.lower())))
        self.backend._capture_single_handshake.assert_called_once()

    def test_conflicting_duplicates_rejected_before_resources(self):
        with self.assertRaises(ValueError):
            self.run_batch((point(), replace(point(), channel=11)))
        self.backend.workspace_manager.create.assert_not_called()


class PmkidWaitTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.event = Event()
        self.runner = Mock()
        self.runner.run.return_value = SimpleNamespace(exit_code=0, cancelled=False, timed_out=False, stdout="100")
        self.process = Mock()
        self.process.is_running.return_value = True
        self.capture = OpenWrtPmkidCapture(self.runner, self.process)
        from modules.capture_services.test_hcx_capabilities import response
        with patch.object(self.runner, "run", return_value=response()):
            plan = self.capture.prepare("2.4G", False, (), session_id="s")
        self.capture.prepare = Mock(return_value=plan)
        self.capture._plan_options = Mock(return_value=("-o", "--silent", "--bpfc=/fixture/filter"))
        self.capture._verify_monitor = Mock()
        self.capture._probe_startup = Mock()
        self.capture._all_filtered_done = Mock(return_value=False)
        self.workspace = SimpleNamespace(remote_dir="/fixture", local_dir=Path("fixture"))
        self.manager = Mock()
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.advance)
        patcher = patch(PMKID + ".time", clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def advance(self, seconds):
        self.now += seconds

    def run_capture(self, idle=30):
        return self.capture.capture(self.workspace, "mock", "s", 100, (), self.manager,
                                    self.event, idle_timeout=idle)

    def test_unchanged_file_exits_at_existing_threshold_without_completion(self):
        result = self.run_capture()
        self.assertEqual(self.now, 45)
        self.assertTrue(result.finished_early)
        self.assertEqual(result.completed_bssids, ())
        self.manager.download_atomic.assert_called_once_with(
            PurePosixPath("/fixture/pmkid.pcapng"),
            self.workspace.local_dir / "pmkid.pcapng", self.event,
        )

    def test_disabled_or_never_observed_data_waits_full_duration(self):
        for idle, size in ((0, 100), (30, None), (30, 0)):
            self.now = 0
            self.capture._remote_file_size = Mock(return_value=size)
            result = self.run_capture(idle)
            self.assertEqual(self.now, 100)
            self.assertFalse(result.finished_early)
            self.assertIn("100", result.early_reason)

    def test_missing_observation_breaks_continuous_idle_evidence(self):
        self.capture._remote_file_size = Mock(side_effect=[100, None, 100, 100, 100])
        self.run_capture()
        self.assertEqual(self.now, 75)

    def test_growth_is_not_completion(self):
        self.capture._remote_file_size = Mock(side_effect=range(1, 20))
        result = self.run_capture()
        self.assertEqual(self.now, 100)
        self.assertEqual(result.completed_bssids, ())

    def test_tool_exit_precedes_idle_decision_and_cleanup_errors_coexist(self):
        self.process.is_running.side_effect = lambda *args: self.now < 45
        self.process.early_exit_detail.return_value = "tool failed"
        self.process.stop.side_effect = RuntimeError("stop failed")
        with patch(PMKID + ".collect_tool_failure_diagnostics", return_value=""), patch(
            PMKID + ".monitor_lost_note", return_value=""
        ), self.assertRaises(CaptureCleanupError) as caught:
            self.run_capture()
        self.assertIn("tool failed", str(caught.exception))
        self.assertIn("stop failed", str(caught.exception))

    def test_size_timeout_does_not_become_idle(self):
        self.runner.run.return_value.timed_out = True
        with self.assertRaises(RuntimeError):
            self.run_capture()
        self.process.stop.assert_called_once()

    def test_cancel_on_size_probe_stops_and_finalizes_capture(self):
        self.capture._remote_file_size = Mock(side_effect=lambda *args: (self.event.set(), 100)[1])
        result = self.run_capture()
        self.assertTrue(result.cancelled)
        self.process.stop.assert_called_once()
        self.manager.download_atomic.assert_called_once()
        final_event = self.manager.download_atomic.call_args.args[2]
        self.assertIsNot(final_event, self.event)
        self.assertFalse(final_event.is_set())


class ResultStateTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.ManualTerminalTests.setUpClass.__func__)
    setUp = fixtures.ManualTerminalTests.setUp
    tearDown = fixtures.ManualTerminalTests.tearDown

    def test_single_late_cancel_retains_all_verdict_results_without_success_actions(self):
        for verdict in ("m1m2", "none", "partial", "unknown"):
            with self.subTest(verdict=verdict):
                self.service.task_controller.begin("handshake", "s")
                self.service.cancel_openwrt_task()
                result = saved(verdict=verdict, path="saved.cap" if verdict in {"m1m2", "unknown"} else "").result
                self.service._on_openwrt_handshake_succeeded(result)
                self.assertIn("已取消", self.messages[-1][0])
                self.assertNotEqual(self.messages[-1][1], "success")
                self.assertEqual(self.service.openwrt_snapshot.task_state, "idle")
        self.assertTrue(self.service.verified_history_snapshot())
        self.assertTrue(self.service.openwrt_snapshot.artifacts)
        self.service._notify_task_result.assert_not_called()
        self.service._maybe_auto_open_dir.assert_not_called()

    def test_single_cancel_during_history_notification_preserves_result(self):
        self.service.task_controller.begin("handshake", "s")
        self.service.verifiedHistoryChanged.connect(lambda _: self.service.cancel_openwrt_task())
        self.service._on_openwrt_handshake_succeeded(saved().result)
        self.assertTrue(self.service.verified_history_snapshot())
        self.assertTrue(self.service.openwrt_snapshot.artifacts)
        self.assertIn("已取消", self.messages[-1][0])
        self.service._notify_task_result.assert_not_called()
        self.service._maybe_auto_open_dir.assert_not_called()

    def test_unknown_batch_summary_does_not_claim_no_effective_result(self):
        self.service.task_controller.begin("handshake", "s")
        self.service._on_openwrt_handshakes_succeeded(HandshakeBatchResult(False, (saved(verdict="unknown"),)))
        self.assertNotIn("无有效结果", self.messages[-1][0].split("\n")[0])
        self.assertIn("尚未验证", self.messages[-1][0])
        self.assertFalse(self.service.verified_history_snapshot())

    def test_persisted_history_skips_without_file_probe_and_clear_survives_reload(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        ap = point().bssid
        with tempfile.TemporaryDirectory() as folder:
            manager = CaptureSettingsManager(Path(folder) / "settings.json")
            manager.save({"openwrt": {"verified_bssids": {ap: {"cap_path": "offline.cap"}}}})
            self.service.set_verified_history(manager.load()["openwrt"]["verified_bssids"])
            self.service._on_openwrt_scan_succeeded(WifiScanResult((point(),), ""))
            request = AutoHandshakeRequest.from_selection(self.service.openwrt_snapshot.access_points, {},
                                                          self.service.verified_history_snapshot())
            self.assertIn(ap, request.completed)
            self.assertTrue(self.service.clear_verified_result(ap))
            manager.save({"openwrt": {"verified_bssids": self.service.verified_history_snapshot()}})
            self.service.set_verified_history(manager.load()["openwrt"]["verified_bssids"])
            self.service._on_openwrt_scan_succeeded(WifiScanResult((point(),), ""))
            self.assertEqual(self.service.openwrt_snapshot.access_points[0].capture_state,
                             AccessPointCaptureState.PENDING)

    def test_pmkid_raw_completion_survives_scan_and_clear_allows_auto_recapture(self):
        ap = point().bssid
        self.service._on_openwrt_pmkid_succeeded(PmkidCaptureResult(
            "saved.pcapng", verdict="convertible", completed_bssids=(ap,),
        ))
        self.assertIn(ap, self.service.verified_history_snapshot())
        self.assertEqual(self.service.openwrt_snapshot.access_points[0].capture_state,
                         AccessPointCaptureState.CAPTURED)
        self.service.task_controller.begin("wifi_scan", "scan")
        self.service._on_openwrt_scan_progress(WifiScanUpdate(1, 5, (point(),)))
        self.service._on_openwrt_scan_succeeded(WifiScanResult((point(),), ""))
        self.assertEqual(self.service.openwrt_snapshot.access_points[0].capture_state,
                         AccessPointCaptureState.CAPTURED)
        self.assertTrue(self.service.clear_verified_result(ap))
        self.service._on_openwrt_scan_succeeded(WifiScanResult((point(),), ""))
        request = AutoHandshakeRequest.from_selection(self.service.openwrt_snapshot.access_points, {},
                                                      self.service.verified_history_snapshot())
        backend = Mock()
        backend.scan_wifi.return_value = WifiScanResult((point(),), "")
        plan = prepare_auto_scan(backend, request, Event(), Mock(), Mock())
        self.assertEqual(plan.status, "ready")
        self.assertTrue(self.service.openwrt_snapshot.artifacts)

    def test_no_progress_is_not_failure_or_completion_and_replays_in_table(self):
        entry = replace(saved(verdict="none", path=""), stop_reason="no_progress")
        self.service.task_controller.begin("handshake", "s")
        self.service._on_openwrt_handshakes_succeeded(HandshakeBatchResult(False, (entry,)))
        state = self.service.openwrt_snapshot.access_points[0].capture_state
        self.assertEqual(state, AccessPointCaptureState.NO_PROGRESS)
        self.assertEqual(self.service.openwrt_snapshot.task_state, "idle")
        self.assertFalse(self.service.verified_history_snapshot())
        from modules.main_pages.packet_capture.openwrt.access_point_table import AccessPointTable
        self.assertEqual(AccessPointTable._status_text(state), "无进展")

    def test_late_pmkid_cancel_keeps_results_without_success_actions(self):
        self.service.task_controller.begin("pmkid_filter", "s")
        self.service.cancel_openwrt_task()
        self.service._on_openwrt_pmkid_succeeded(PmkidCaptureResult(
            "saved.pcapng", completed_bssids=(point().bssid,),
        ))
        self.assertTrue(self.service.verified_history_snapshot())
        self.assertNotEqual(self.messages[-1][1], "success")
        self.service._notify_task_result.assert_not_called()
        self.service._maybe_auto_open_dir.assert_not_called()

    def test_no_result_has_no_artifact_or_open_directory(self):
        self.service.task_controller.begin("pmkid_global","s")
        before=self.service.openwrt_snapshot.artifacts
        self.service._on_openwrt_pmkid_succeeded(PmkidCaptureResult(
            "",verdict="partial",verdict_detail="no usable result",
            early_reason="configured duration reached",
        ))
        self.assertEqual(self.service.openwrt_snapshot.artifacts,before)
        self.service._maybe_auto_open_dir.assert_called_once_with(False)
        self.assertIn("configured duration reached",self.messages[-1][0])
        self.assertNotIn("原始包已保留",self.messages[-1][0])
        self.service._notify_task_result.assert_not_called()

    def test_settings_rounds_and_idle_values_save_and_reopen_unchanged(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        from modules.main_pages.packet_capture.openwrt.capture_settings_page import CaptureSettingsPage
        with tempfile.TemporaryDirectory() as folder, patch.object(CaptureSettingsPage, "_refresh_dictionary_count"):
            manager = CaptureSettingsManager(Path(folder) / "settings.json")
            settings = manager.normalize({"openwrt": {"handshake_rounds": 7,
                "handshake_rounds_infinite": True, "pmkid_idle_timeout_seconds": 0}})["openwrt"]
            page = CaptureSettingsPage(self.service, settings)
            try:
                # 无限循环时轮数整行隐藏，只剩模式下拉可见。
                self.assertEqual(page.handshake_rounds_mode.currentData(), "infinite")
                self.assertIn("无限循环", page.handshake_rounds_mode.currentText())
                for index in range(page._rounds_number_row.count()):
                    widget = page._rounds_number_row.itemAt(index).widget()
                    if widget is not None:
                        self.assertTrue(widget.isHidden())
                manager.save({"openwrt": page.collect_settings()})
                reopened = manager.load()["openwrt"]
                self.assertEqual(reopened["handshake_rounds"], 7)
                self.assertTrue(reopened["handshake_rounds_infinite"])
                self.assertEqual(reopened["pmkid_idle_timeout_seconds"], 0)
                # 切回固定轮数后轮数行重新出现，改值可保存。
                page.handshake_rounds_mode.setCurrentIndex(0)
                for index in range(page._rounds_number_row.count()):
                    widget = page._rounds_number_row.itemAt(index).widget()
                    if widget is not None:
                        self.assertFalse(widget.isHidden())
                page.handshake_rounds.setValue(5)
                resaved = manager.save({"openwrt": page.collect_settings()})["openwrt"]
                self.assertEqual(resaved["handshake_rounds"], 5)
                self.assertFalse(resaved["handshake_rounds_infinite"])
            finally:
                page.cancel_preview()
                page.deleteLater()


if __name__ == "__main__":
    unittest.main()
