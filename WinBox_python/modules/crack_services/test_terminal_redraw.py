"""终端重绘、部分覆盖与长时间监督；全部使用内存和虚拟时间。"""

import unittest
from collections import deque
from types import SimpleNamespace
from unittest.mock import patch

from .output_protocol import HashcatOutputProtocol
from .hashcat_runner import HashcatRunner


class TerminalRedrawTests(unittest.TestCase):
    def test_twenty_five_minutes_of_fragmented_redraw_keeps_status_alive(self):
        now = [0.0]
        runner = HashcatRunner(None)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = runner._last_activity = 0.0
        protocol = HashcatOutputProtocol(lambda row: runner._parse_status_line(row, "fixture"), lambda *_: None)
        with patch("modules.crack_services.hashcat_runner.time", SimpleNamespace(monotonic=lambda: now[0])):
            for second in range(0, 1502, 2):
                now[0] = second
                raw = (f"\x1b[1;1HStatus...........: Running\x1b[K"
                       f"\x1b[2;1HSpeed.#02........: 717.0 kH/s\x1b[K"
                       f"\x1b[3;1HProgress.........: {829108225 + second}/2034496716\x1b[K"
                       f"\x1b[4;1HHardware.Mon.#02.: Temp: 50c Util:100%\x1b[K").encode()
                for offset in range(0, len(raw), 7):
                    protocol.feed(raw[offset:offset + 7])
                self.assertLess(second - runner._last_activity, runner.STARTUP_TIMEOUT)
        self.assertGreater(protocol.line_count, 2000)
        self.assertLessEqual(len(protocol.rows), 40)
        self.assertLessEqual(sum(map(len, protocol.rows.values())), 40 * 16384)

    def test_horizontal_patch_reconstructs_field_name_and_new_value(self):
        rows = []
        protocol = HashcatOutputProtocol(rows.append, lambda *_: None)
        protocol.feed(b"\x1b[1;1HProgress.........: 100/1000\x1b[2;1HStatus...........: Running")
        protocol.feed(b"\x1b[1;20H200\x1b[2;1H")
        self.assertEqual(rows[-1], "Progress.........: 200/1000")

    def test_split_osc_and_sgr_utf8_crlf_and_erase_line(self):
        rows = []
        protocol = HashcatOutputProtocol(rows.append, lambda *_: None)
        raw = "\x1b]0;标题\x1b\\\x1b[32mStatus...........: Running\x1b[0m\r\nProgress.........: 999/1000\r\x1b[2KProgress.........: 1/10\r\n".encode()
        for byte in raw:
            protocol.feed(bytes((byte,)))
        protocol.finish()
        self.assertIn("Status...........: Running", rows)
        self.assertIn("Progress.........: 1/10", rows)
        self.assertFalse(any("\x1b" in row or "标题" in row for row in rows))

    def test_crlf_blank_line_flushes_speed_fallback_and_later_update(self):
        events = []
        runner = HashcatRunner(None, events.append)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = 0
        protocol = HashcatOutputProtocol(lambda row: runner._parse_status_line(row, "fixture"), lambda *_: None)
        protocol.feed(b"Speed.#1.........: 12.3 MH/s\r\nSpeed.#*.........: N/A\r\n\r\n")
        self.assertEqual(events[-1]["speed"], "12.3 MH/s")
        protocol.feed(b"Speed.#02........: 717.0 kH/s\r\n\r\n")
        self.assertEqual(events[-1]["speed"], "717.0 kH/s")


if __name__ == "__main__":
    unittest.main()
