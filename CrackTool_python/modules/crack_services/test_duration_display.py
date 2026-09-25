"""时长显示边界验证；不改变引擎数值、期限及剩余时间估算。"""

import unittest
from unittest.mock import patch

from .progress_metrics import format_duration_hms, format_eta_hms
from .wordlist_operations import WordlistRequest, _Control


class DurationDisplayTests(unittest.TestCase):
    def test_duration_boundaries(self):
        for value, expected in ((0, "0 时 0 分 0 秒"), (59.9, "0 时 0 分 59 秒"),
                                (60, "0 时 1 分 0 秒"), (3600, "1 时 0 分 0 秒"),
                                (24616.98, "6 时 50 分 16 秒"), (90061, "25 时 1 分 1 秒")):
            with self.subTest(value=value):
                self.assertEqual(format_duration_hms(value), expected)

    def test_eta_preserves_unknown_and_estimate(self):
        self.assertEqual(format_eta_hms("约 00:00:15"), "约 0 时 0 分 15 秒")
        self.assertEqual(format_eta_hms("2天 03:04:05"), "51 时 4 分 5 秒")
        self.assertEqual(format_eta_hms("正在估算"), "正在估算")
        self.assertEqual(format_eta_hms(""), "")

    def test_live_wordlist_duration(self):
        events = []
        with patch("modules.crack_services.wordlist_operations.time.monotonic", return_value=100) as clock:
            control = _Control(WordlistRequest("auto", ()), None, events.append)
            clock.return_value = 24716.98
            control.report("去重中", 1, 2)
        self.assertIn("耗时 6 时 50 分 16 秒", events[-1]["detail"])


if __name__ == "__main__":
    unittest.main()
