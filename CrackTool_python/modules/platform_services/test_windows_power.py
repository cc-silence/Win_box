"""电源能力、权限和后台协议测试；所有 Windows API 均为 mock。"""

import ctypes
import unittest
from contextlib import contextmanager
from threading import Event
from unittest.mock import Mock, patch

from . import windows_power as power


class WindowsPowerTests(unittest.TestCase):
    """隔离 DLL 加载和外部命令，测试绝不触发真实电源动作。"""

    def setUp(self):
        self.dll = Mock()
        self.dll.GetPwrCapabilities.return_value = True
        self.dll.SetSuspendState.return_value = True
        for name, value in (("is_windows", True), ("ctypes.WinDLL", self.dll),
                            ("subprocess.run", None)):
            mock = patch.object(power, name, return_value=value) if "." not in name else patch(
                f"{power.__name__}.{name}", return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        self.caps = power.SystemPowerCapabilities(SystemS4=1, HiberFilePresent=1,
                                                   HiberFileType=2, SystemS3=1)

    def invoke(self, action="hibernate", cancel=None):
        with patch.object(power, "query_power_capabilities", return_value=self.caps), \
                patch.object(power, "_shutdown_privilege"):
            return power.perform_power_action(action, cancel)

    def test_sdk_layout(self):
        self.assertEqual(ctypes.sizeof(power.SystemPowerCapabilities), 76)
        for field, offset in (("AoAc", 20), ("HiberFileType", 22),
                              ("BatteryScale", 32), ("DefaultLowLatencyWake", 72)):
            self.assertEqual(getattr(power.SystemPowerCapabilities, field).offset, offset)

    def test_known_unavailable_falls_back_once_with_reason(self):
        for field, value, reason in (("SystemS4", 0, "S4"),
                                     ("HiberFilePresent", 0, "休眠文件未启用"),
                                     ("HiberFileType", 0, "休眠文件未启用"),
                                     ("HiberFileType", 1, "精简")):
            with self.subTest(field=field, value=value):
                original = getattr(self.caps, field)
                setattr(self.caps, field, value)
                self.assertIn(reason, self.invoke())
                self.dll.SetSuspendState.assert_called_once_with(False, False, False)
                self.dll.SetSuspendState.reset_mock()
                setattr(self.caps, field, original)

    def test_full_hibernation(self):
        self.invoke()
        self.dll.SetSuspendState.assert_called_once_with(True, False, False)

    def test_modern_standby(self):
        self.caps.SystemS3 = 0
        self.caps.AoAc = 1
        self.invoke("sleep")
        self.dll.SetSuspendState.assert_called_once_with(False, False, False)

    def test_neither_available(self):
        self.caps.SystemS4 = self.caps.SystemS3 = 0
        with self.assertRaisesRegex(OSError, "S4.*睡眠不可用"):
            self.invoke()
        self.dll.SetSuspendState.assert_not_called()

    def test_unknown_file_type(self):
        self.caps.HiberFileType = 3
        with self.assertRaisesRegex(OSError, "无法确认"):
            self.invoke()
        self.dll.SetSuspendState.assert_not_called()

    def test_query_failure_no_invoke(self):
        self.dll.GetPwrCapabilities.return_value = False
        with patch.object(ctypes, "get_last_error", return_value=5):
            with self.assertRaisesRegex(OSError, "GetPwrCapabilities"):
                power.perform_power_action("hibernate")
        self.dll.SetSuspendState.assert_not_called()

    def test_query_uses_mock_buffer(self):
        def fill(pointer):
            ctypes.memmove(pointer, ctypes.byref(self.caps), ctypes.sizeof(self.caps))
            return True
        self.dll.GetPwrCapabilities.side_effect = fill
        self.assertEqual(power.query_power_capabilities().HiberFileType, 2)

    def test_cancel_before_query(self):
        cancel = Event()
        cancel.set()
        with patch.object(power, "query_power_capabilities") as query:
            self.assertIn("取消", power.perform_power_action("hibernate", cancel))
        query.assert_not_called()
        self.dll.SetSuspendState.assert_not_called()

    def test_cancel_immediately_before_native_call(self):
        cancel = Event()
        @contextmanager
        def privilege():
            cancel.set()
            yield
        with patch.object(power, "query_power_capabilities", return_value=self.caps), \
                patch.object(power, "_shutdown_privilege", privilege):
            self.assertIn("取消", power.perform_power_action("hibernate", cancel))
        self.dll.SetSuspendState.assert_not_called()

    def test_native_failure_never_retries_sleep(self):
        self.dll.SetSuspendState.return_value = False
        with patch.object(ctypes, "get_last_error", return_value=5):
            with self.assertRaisesRegex(OSError, "SetSuspendState\\(hibernate\\)"):
                self.invoke()
        self.dll.SetSuspendState.assert_called_once_with(True, False, False)

    def test_privilege_denied_no_invoke(self):
        self.dll.OpenThreadToken.return_value = False
        with patch.object(power, "query_power_capabilities", return_value=self.caps), \
                patch.object(ctypes, "get_last_error", return_value=5):
            with self.assertRaisesRegex(OSError, "OpenThreadToken"):
                power.perform_power_action("hibernate")
        self.dll.SetSuspendState.assert_not_called()
        self.dll.OpenProcessToken.assert_not_called()

    def test_privilege_restored_after_native_failure(self):
        self.dll.SetSuspendState.return_value = False
        with patch.object(power, "query_power_capabilities", return_value=self.caps), \
                patch.object(ctypes, "get_last_error", return_value=0):
            with self.assertRaisesRegex(OSError, "SetSuspendState"):
                power.perform_power_action("hibernate")
        self.assertEqual(self.dll.AdjustTokenPrivileges.call_count, 2)
        self.dll.CloseHandle.assert_called_once()

    def test_restore_failure_explicit(self):
        self.dll.AdjustTokenPrivileges.side_effect = [True, False]
        with patch.object(power, "query_power_capabilities", return_value=self.caps), \
                patch.object(ctypes, "get_last_error", return_value=0):
            with self.assertRaisesRegex(OSError, "恢复 SeShutdownPrivilege"):
                power.perform_power_action("hibernate")
        self.dll.SetSuspendState.assert_called_once_with(True, False, False)
        self.dll.CloseHandle.assert_called_once()

    def test_original_privilege_state_is_restored(self):
        def adjust(token, disable, desired, size, previous, length):
            if previous is not None:
                state = ctypes.cast(previous, ctypes.POINTER(power._TokenPrivileges)).contents
                state.PrivilegeCount = 1
                state.Luid.LowPart = 19
                state.Attributes = 0
            else:
                state = ctypes.cast(desired, ctypes.POINTER(power._TokenPrivileges)).contents
                self.assertEqual((state.PrivilegeCount, state.Luid.LowPart, state.Attributes),
                                 (1, 19, 0))
            return True
        self.dll.AdjustTokenPrivileges.side_effect = adjust
        with patch.object(ctypes, "get_last_error", return_value=0):
            with power._shutdown_privilege():
                pass
        self.assertEqual(self.dll.AdjustTokenPrivileges.call_count, 2)
        self.dll.CloseHandle.assert_called_once()

    def test_unassigned_privilege_no_invoke(self):
        with patch.object(power, "query_power_capabilities", return_value=self.caps), \
                patch.object(ctypes, "get_last_error", side_effect=[1300, 0]):
            with self.assertRaisesRegex(OSError, "启用 SeShutdownPrivilege"):
                power.perform_power_action("hibernate")
        self.dll.SetSuspendState.assert_not_called()
        self.dll.CloseHandle.assert_called_once()

    def test_background_result_and_cancel_protocol(self):
        from modules.crack_services.background_job import CrackBackgroundJob
        job = CrackBackgroundJob("power", ("hibernate",))
        with patch.object(power, "perform_power_action", return_value="fallback notice") as invoke:
            job._run()
        invoke.assert_called_once_with("hibernate", cancel_event=job.cancel)
        self.assertEqual(job.result, "fallback notice")
        self.assertEqual(job.error, "")


if __name__ == "__main__":
    unittest.main()
