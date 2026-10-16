"""两阶段启动的射频预检回归：后台只读、服务单槽、过期/取消丢弃。远端全部 mock。"""

import os
import tempfile
import time
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from modules.capture_services.backends.openwrt_backend import TakeoverProbeEntry
from modules.capture_services.capture_service import CaptureService
from modules.capture_services.openwrt.models import (
    AccessPointInfo, OpenWrtConnectionState, OpenWrtSessionSnapshot,
)


BACKEND = "modules.capture_services.backends.openwrt_backend"


def point(suffix="01", channel=6):
    return AccessPointInfo(f"02:00:00:00:00:{suffix}", ssid=f"s{suffix}", channel=channel)


def entry(suffix="01", **kwargs):
    values = {"bssid": f"02:00:00:00:00:{suffix}", "ssid": f"s{suffix}",
              "band": "2.4G", "channel": 6, "phy": "phy1", "phy_channel": 6,
              "busy": True, "need_takeover": True}
    values.update(kwargs)
    return TakeoverProbeEntry(**values)


class TakeoverProbeServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = CaptureService()
        self.service.router_signals._try_auto_refresh = Mock()
        self.service._notify_task_result = Mock()
        backend = self.service.openwrt_backend
        backend.ssh_client = SimpleNamespace(connected=True)
        backend.snapshot = OpenWrtSessionSnapshot(
            connection_state=OpenWrtConnectionState.CONNECTED,
            access_points=(point(), point("02", channel=1)),
        )
        self.received = []
        self.service.takeoverProbeFinished.connect(
            lambda pid, entries, error, cancelled: self.received.append(
                (pid, entries, error, cancelled)))

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(predicate(), "Qt condition did not complete within five seconds")

    def finish(self):
        self.wait_for(lambda: not self.service._openwrt_workers)
        self.assertFalse(self.service.task_controller.busy)

    def test_probe_success_emits_entries_and_frees_slot(self):
        self.service.openwrt_backend.probe_handshake_takeover = Mock(
            return_value=(entry(), entry("02", phy="phy0", phy_channel=1)))
        probe_id = self.service.probe_openwrt_takeover_async({}, ("02:00:00:00:00:01", "02:00:00:00:00:02"))
        self.assertTrue(probe_id)
        self.finish()
        self.assertEqual(len(self.received), 1)
        pid, entries, error, cancelled = self.received[0]
        self.assertEqual(pid, probe_id)
        self.assertEqual(len(entries), 2)
        self.assertEqual(error, "")
        self.assertFalse(cancelled)
        # 槽已释放，可立即再预检或开跑。
        self.service.openwrt_backend.probe_handshake_takeover = Mock(return_value=(entry(),))
        probe_id2 = self.service.probe_openwrt_takeover_async({}, ("02:00:00:00:00:01",))
        self.assertTrue(probe_id2)
        self.assertNotEqual(probe_id2, probe_id)
        self.finish()
        self.assertEqual(len(self.received), 2)

    def test_probe_refused_when_busy_or_disconnected_or_empty(self):
        self.assertEqual(
            self.service.probe_openwrt_takeover_async({}, ("02:00:00:00:00:99",)), "")
        event = self.service.task_controller.begin("handshake", "occupy", "starting")
        self.assertIsNotNone(event)
        try:
            self.assertEqual(
                self.service.probe_openwrt_takeover_async({}, ("02:00:00:00:00:01",)), "")
        finally:
            self.service.task_controller.finish()
        self.service.openwrt_backend.snapshot = OpenWrtSessionSnapshot(
            connection_state=OpenWrtConnectionState.DISCONNECTED,
            access_points=(point(),))
        self.assertEqual(
            self.service.probe_openwrt_takeover_async({}, ("02:00:00:00:00:01",)), "")
        self.assertEqual(self.received, [])

    def test_probe_cancel_never_reports_success(self):
        gate = Event()
        started = Event()

        def slow_probe(*args):
            started.set()
            self.assertTrue(gate.wait(5), "test gate timed out")
            return (entry(),)

        self.service.openwrt_backend.probe_handshake_takeover = Mock(side_effect=slow_probe)
        probe_id = self.service.probe_openwrt_takeover_async({}, ("02:00:00:00:00:01",))
        self.assertTrue(probe_id)
        self.wait_for(started.is_set)
        self.assertTrue(self.service.cancel_openwrt_task())
        gate.set()
        self.finish()
        self.assertEqual(len(self.received), 1)
        pid, entries, error, cancelled = self.received[0]
        self.assertEqual(pid, probe_id)
        self.assertTrue(cancelled)
        self.assertEqual(entries, ())

    def test_stale_probe_results_are_dropped(self):
        self.service._takeover_probe_id = "fresh"
        self.service._on_takeover_probe_succeeded("stale", (entry(),), False)
        self.service._on_takeover_probe_failed("stale", "boom", False)
        self.assertEqual(self.received, [])
        self.assertEqual(self.service._takeover_probe_id, "fresh")


class ProbeBackendTests(unittest.TestCase):
    def test_read_failure_marks_every_target_without_probe(self):
        from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend

        backend = OpenWrtCaptureBackend()
        with patch(BACKEND + ".read_iwdev_complete", side_effect=RuntimeError("no ssh")) as reader:
            entries = backend.probe_handshake_takeover((point(), point("02", channel=1)), {})
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(entry.error for entry in entries))
        self.assertTrue(all(not entry.need_takeover for entry in entries))

    def test_strict_mode_never_requires_takeover(self):
        from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend

        backend = OpenWrtCaptureBackend()
        interfaces = {"phy0": [], "phy1": ["ap1"]}
        channels = {"phy1": 44}
        with patch(BACKEND + ".read_iwdev_complete",
                   return_value=(interfaces, channels, {"expected": ("phy0", "phy1")})), patch(
                       BACKEND + ".require_idle_phy", return_value=None), patch.object(
                       OpenWrtCaptureBackend, "_phy_supports_band", return_value=True), patch.object(
                       OpenWrtCaptureBackend, "_phy_supports_channel", return_value=True):
            entries = backend.probe_handshake_takeover(
                (AccessPointInfo("02:00:00:00:00:01", channel=44),), {"idle_radio_only": True})
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].phy, "phy0")
        self.assertFalse(entries[0].need_takeover)


if __name__ == "__main__":
    unittest.main()
