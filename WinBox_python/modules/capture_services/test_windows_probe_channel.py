"""Windows 环境探测消息串台回归：只能进网卡页，不得进路由器信息通道。"""

import os
import sys
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from PySide6.QtWidgets import QApplication

from modules.capture_services import capture_service as cs


class _FailingWindowsBackend:
    def probe(self, cancel_event=None):
        raise TimeoutError("netsh 无线能力检测超时。")


class WindowsProbeChannelTests(unittest.TestCase):
    """验证探测失败只发 windowsMessageGenerated，不发路由器用的 messageGenerated。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.service = cs.CaptureService()
        self.service.windows_backend = _FailingWindowsBackend()
        self.windows_msgs = []
        self.router_msgs = []
        self.service.windowsMessageGenerated.connect(
            lambda text, level: self.windows_msgs.append((text, level))
        )
        self.service.messageGenerated.connect(
            lambda text, level: self.router_msgs.append((text, level))
        )

    def tearDown(self):
        self.service._shutting_down = True

    def test_failure_only_on_windows_channel(self):
        started = self.service.probe_windows_capabilities_async()
        self.assertTrue(started)
        deadline = time.monotonic() + 15
        while self.service._probe_thread is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        for _i in range(5):
            self.app.processEvents()
        self.assertTrue(self.windows_msgs, "Windows 通道应有错误消息")
        self.assertEqual(self.windows_msgs[0][1], "error")
        self.assertIn("netsh 无线能力检测超时", self.windows_msgs[0][0])
        self.assertEqual(self.router_msgs, [], "路由器信息通道不得收到 Windows 探测消息")


if __name__ == "__main__":
    unittest.main()