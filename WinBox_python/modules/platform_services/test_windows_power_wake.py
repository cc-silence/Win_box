"""睡眠唤醒报告的定向回归；隔离所有 DLL 和系统命令，绝不执行真实睡眠。"""

import ctypes
import unittest
from unittest.mock import Mock, patch

from . import windows_power as power


class WindowsPowerWakeTests(unittest.TestCase):
    """核对实际 API 参数、原生能力缓冲区及诊断经后台返回的内容。"""

    def setUp(self):
        self.dll = Mock()
        self.dll.SetSuspendState.return_value = True
        self.caps = power.SystemPowerCapabilities(
            SystemS3=1, SystemS4=1, HiberFilePresent=1, HiberFileType=2)
        for target, options in (
            ("is_windows", {"return_value": True}),
            ("query_power_capabilities", {"return_value": self.caps}),
            ("_shutdown_privilege", {}),
        ):
            mock = patch.object(power, target, **options)
            mock.start()
            self.addCleanup(mock.stop)
        mock = patch.object(ctypes, "WinDLL", return_value=self.dll)
        mock.start()
        self.addCleanup(mock.stop)
        mock = patch.object(power.subprocess, "run", side_effect=AssertionError("external command"))
        mock.start()
        self.addCleanup(mock.stop)

    def test_sleep_with_full_hiberfile_never_requests_hibernation(self):
        for state in ("SystemS1", "SystemS2", "SystemS3", "AoAc"):
            with self.subTest(state=state):
                for name in ("SystemS1", "SystemS2", "SystemS3", "AoAc"):
                    setattr(self.caps, name, int(name == state))
                self.caps.FastSystemS4 = 1
                message = power.perform_power_action("sleep")
                self.dll.SetSuspendState.assert_called_once_with(False, False, False)
                self.assertIn("requested=sleep; effective=sleep", message)
                self.assertIn("bHibernate=False, bForce=False, bWakeupEventsDisabled=False", message)
                self.assertIn(f"{state}=1", message)
                self.assertIn("HiberFileType=2", message)
                self.assertIn("不代表已核实实际睡眠状态", message)
                self.dll.SetSuspendState.reset_mock()

    def test_fallback_diagnostic_preserves_original_request(self):
        self.caps.HiberFileType = 1
        message = power.perform_power_action("hibernate")
        self.dll.SetSuspendState.assert_called_once_with(False, False, False)
        self.assertIn("requested=hibernate; effective=sleep", message)
        self.assertIn("精简休眠文件", message)
        self.assertIn("HiberFileType=1", message)

    def test_hibernation_and_failure_report_exact_arguments(self):
        self.dll.SetSuspendState.return_value = False
        with patch.object(ctypes, "get_last_error", return_value=5):
            with self.assertRaises(OSError) as caught:
                power.perform_power_action("hibernate")
        self.dll.SetSuspendState.assert_called_once_with(True, False, False)
        self.assertIn("requested=hibernate; effective=hibernate", str(caught.exception))
        self.assertIn("bHibernate=True, bForce=False, bWakeupEventsDisabled=False", str(caught.exception))

    def test_native_sdk_bytes_are_read_at_correct_offsets(self):
        # 用独立 SDK 字节偏移填充，避免同一结构写入和读出掩盖布局错误。
        raw = bytearray(76)
        for offset, value in ((5, 1), (6, 1), (8, 1), (20, 1), (22, 2)):
            raw[offset] = value
        def fill(pointer):
            ctypes.memmove(pointer, bytes(raw), len(raw))
            return True
        self.dll.GetPwrCapabilities.side_effect = fill
        # setUp 的 mock 仅用于动作测试；这里验证真实查询的签名和缓冲区。
        caps = _query_power_capabilities()
        self.assertEqual((caps.SystemS3, caps.SystemS4, caps.HiberFilePresent,
                          caps.AoAc, caps.HiberFileType), (1, 1, 1, 1, 2))
        self.assertEqual(self.dll.GetPwrCapabilities.argtypes,
                         [ctypes.POINTER(power.SystemPowerCapabilities)])
        self.assertEqual(self.dll.GetPwrCapabilities.restype, ctypes.wintypes.BOOLEAN)

    def test_background_returns_sleep_diagnostic_without_changing_action(self):
        from modules.crack_services.background_job import CrackBackgroundJob
        job = CrackBackgroundJob("power", ("sleep",))
        job._run()
        self.assertEqual(job.error, "")
        self.assertIn("requested=sleep; effective=sleep", job.result)
        self.assertIn("bWakeupEventsDisabled=False", job.result)
        self.dll.SetSuspendState.assert_called_once_with(False, False, False)


_query_power_capabilities = power.query_power_capabilities


if __name__ == "__main__":
    unittest.main()
