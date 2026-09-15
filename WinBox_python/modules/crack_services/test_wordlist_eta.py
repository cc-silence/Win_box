"""字典阶段剩余时间使用已处理工作量，不扫描行数或计入暂停间隔。"""

import unittest
from unittest.mock import patch

from . import wordlist_operations as engine


class WordlistEtaTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        timer = patch.object(engine.time, 'monotonic', side_effect=lambda: self.now)
        timer.start()
        self.addCleanup(timer.stop)
        self.payloads = []
        self.control = engine._Control(engine.WordlistRequest('auto', ()), None, self.payloads.append)

    def test_all_pending_bytes_not_current_file_percentage(self):
        self.control.begin_eta('去重中', 1000)
        self.now += 10
        self.control.report('去重中', 100, 100, eta_current=100)
        self.assertIn('去重阶段剩余约 0 时 1 分 30 秒', self.payloads[-1]['detail'])
        self.assertIn('不含结果写出', self.payloads[-1]['detail'])

    def test_new_baseline_excludes_pause_and_previous_work(self):
        self.control.begin_eta('去重中', 1000)
        self.now += 10000
        self.control.begin_eta('去重中', 400)
        self.now += 2
        self.control.report('去重中', 700, 1000, eta_current=100)
        self.assertIn('剩余约 0 时 0 分 6 秒', self.payloads[-1]['detail'])

    def test_no_sample_and_independent_output_stage(self):
        self.control.begin_eta('去重中', 1000)
        self.control.report('去重中', eta_current=0)
        self.assertIn('正在估算', self.payloads[-1]['detail'])
        self.now += 10
        self.control.begin_eta('保存结果', 200)
        self.now += 4
        self.control.report('保存结果', 100, 200, eta_current=100)
        self.assertIn('写出阶段剩余约 0 时 0 分 4 秒', self.payloads[-1]['detail'])
        self.assertNotIn('不含结果写出', self.payloads[-1]['detail'])
        self.control.report('完成', 200, 200)
        self.assertNotIn('剩余', self.payloads[-1]['detail'])


if __name__ == '__main__':
    unittest.main()
