"""Offline regression coverage for capture review and early completion."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import struct
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from modules.capture_services.test_result_policy import packet, pcap, pcapng
from modules.capture_services.test_auto_handshake import point
from modules.capture_services.openwrt.result_converter import analyze_handshake_cap, write_22000
from modules.capture_services.openwrt.handshake_capture import OpenWrtHandshakeCapture
from modules.capture_services import test_login_messages as login_tests


def message(kind, nonce=2, replay=2):
    frame = bytearray(packet(1 if kind == 3 else 2, nonce=nonce, replay=replay))
    frame[-94:-92] = (0x03ca if kind == 3 else 0x030a).to_bytes(2, "big")
    frame[-18:-2] = bytes([3]) * 16
    return bytes(frame)


class CaptureReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "input.cap"

    def analyze(self, blob):
        self.path.write_bytes(blob)
        return analyze_handshake_cap(self.path)[0]

    def test_zero_mic_is_not_usable(self):
        invalid = bytearray(packet(2, nonce=2))
        invalid[-18:-2] = bytes(16)
        self.assertEqual(self.analyze(pcap(packet(1), invalid)).status, "partial")

    def test_nonzero_m4_pairs_convert_with_correct_message_pair(self):
        for first, expected, mp in ((packet(1), "m1m4", "01"), (message(3), "m3m4", "05")):
            with self.subTest(expected=expected):
                self.assertEqual(self.analyze(pcap(first, message(4))).status, expected)
                output = Path(self.tmp.name) / "output.22000"
                write_22000(self.path, "fixture", "", output)
                self.assertEqual(output.read_text().strip().split("*")[-1], mp)

    def test_zero_nonce_m4_does_not_supply_client_nonce(self):
        self.assertEqual(self.analyze(pcap(packet(1), message(4, nonce=0))).status, "partial")

    def test_distant_classic_messages_do_not_pair(self):
        blob = bytearray(pcap(packet(1), packet(2, nonce=2)))
        struct.pack_into("<I", blob, 24 + 16 + len(packet(1)), 86400)
        self.assertEqual(self.analyze(blob).status, "partial")

    def test_distant_pcapng_messages_do_not_pair(self):
        blob = bytearray(pcapng(packet(1), packet(2, nonce=2)))
        offset = 0
        seen = 0
        while offset < len(blob):
            kind, length = struct.unpack_from("<II", blob, offset)
            if kind == 6:
                seen += 1
                if seen == 2:
                    ticks = 86400 * 1000000
                    struct.pack_into("<II", blob, offset + 12, ticks >> 32, ticks & 0xffffffff)
            offset += length
        self.assertEqual(self.analyze(blob).status, "partial")

    def test_live_success_stops_before_limit_and_still_finalizes(self):
        runner, process, manager = Mock(), Mock(), Mock()
        runner.run.return_value = SimpleNamespace(exit_code=0, timed_out=False, cancelled=False)
        process.is_running.return_value = True
        capture = OpenWrtHandshakeCapture(runner, process)
        capture._verify_tuned_channel = Mock()
        manager.download_atomic.side_effect = lambda remote, local, event: local.write_bytes(pcap(packet(1), packet(2, nonce=2)))
        now = [0.0]
        clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
        workspace = SimpleNamespace(remote_dir="/fixture", local_dir=Path(self.tmp.name))
        with patch("modules.capture_services.openwrt.handshake_capture.time", clock):
            result = capture.capture_passive(workspace, "mock", "s", point(), 60, manager, Event())
        self.assertEqual(now[0], 15)
        self.assertEqual(result.verdict, "m1m2")
        process.stop.assert_called_once()
        self.assertFalse((workspace.local_dir / "handshake-live.cap").exists())

    def test_windows_permission_failure_has_retry_advice(self):
        error = OSError("denied")
        error.winerror = 10013
        text = login_tests.LoginMessageTests().failure(error)
        self.assertIn("Windows", text)
        self.assertIn("\u91cd\u65b0\u767b\u5f55", text)
        self.assertNotIn("\u5df2\u56de\u5e94", text)


if __name__ == "__main__":
    unittest.main()
