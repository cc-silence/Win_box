"""使用合成结构与模拟 WinAPI 验证钩子；禁止安装真实系统钩子。"""

import ctypes
import importlib.util
import io
from pathlib import Path
import unittest
from contextlib import redirect_stderr
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject, Qt, Slot


class WindowControlHotkeysTests(unittest.TestCase):
    """隔离加载平台模块，所有系统入口在加载前替换。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.api = Mock()
        self.api.SetWindowsHookExW.return_value = 0xFEDCBA9876543210
        self.api.UnhookWindowsHookEx.return_value = 1
        self.api.CallNextHookEx.return_value = -0x123456789
        self.api.GetForegroundWindow.return_value = 0x123456789ABC
        self.modifiers = set()
        self.api.GetAsyncKeyState.side_effect = lambda key: -32768 if key in self.modifiers else 0
        self.loader = patch.object(ctypes, "WinDLL", return_value=self.api)
        self.loader.start()
        self.addCleanup(self.loader.stop)
        self.windll = patch.object(ctypes, "windll", Mock())
        self.blocked_windll = self.windll.start()
        self.addCleanup(self.windll.stop)
        spec = importlib.util.spec_from_file_location(
            "isolated_window_hotkeys", Path(__file__).with_name("window_control_hotkeys.py"))
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.api.SetWindowsHookExW.assert_not_called()
        self.assertEqual(self.blocked_windll.mock_calls, [])
        self.service = self.module.WindowControlHotkeys()
        self.actions = []
        self.service.actionGained.connect(self.actions.append)
        self.service.start(self.api.GetForegroundWindow.return_value)
        self.addCleanup(self.service.stop)

    def event(self, key=0x41, message=None, flags=0, code=0):
        info = self.module._KBDLLHOOKSTRUCT(vkCode=key, flags=flags)
        address = ctypes.addressof(info)
        self.assertGreater(address, 0xFFFFFFFF)
        message = self.module.WM_KEYDOWN if message is None else message
        return self.service._callback_ref(code, message, address), address

    def test_normal_events_forward_once_without_callback_errors(self):
        for code, message in [(0, 0x100), (0, 0x101), (0, 0x104), (0, 0x105), (-1, 0x100), (0, 0x999)]:
            with self.subTest(code=code, message=message):
                self.api.CallNextHookEx.reset_mock()
                errors = io.StringIO()
                with redirect_stderr(errors):
                    result, address = self.event(code=code, message=message)
                self.assertEqual(errors.getvalue(), "")
                self.assertEqual(result, -0x123456789)
                self.api.CallNextHookEx.assert_called_once_with(None, code, message, address)
        self.assertEqual(self.actions, [])

    def test_native_signatures_preserve_pointer_bits_and_signed_return(self):
        api = self.api
        self.assertEqual(ctypes.sizeof(api.CallNextHookEx.restype), 8)
        self.assertEqual(api.CallNextHookEx.restype(-1).value, -1)
        self.assertEqual(api.CallNextHookEx.argtypes[3](0x123456789ABC).value, 0x123456789ABC)
        high = 0xFEDCBA9876543210
        self.assertEqual(api.SetWindowsHookExW.restype(high).value, high)
        self.assertEqual(api.UnhookWindowsHookEx.argtypes[0](high).value, high)
        self.assertEqual(api.GetForegroundWindow.restype(high).value, high)
        self.assertEqual(self.service._callback_ref(-1, 0, -0x123456789), -0x123456789)
        api.CallNextHookEx.assert_called_with(None, -1, 0, -0x123456789)

    def test_only_foreground_win_arrows_match(self):
        for modifiers in [set(), {0x5B, 0x10}, {0x5B, 0x11}, {0x5B, 0x12}]:
            self.modifiers = modifiers
            self.assertEqual(self.event(0x26)[0], -0x123456789)
        self.modifiers = {0x5B}
        self.api.GetForegroundWindow.return_value = None
        self.assertEqual(self.event(0x26)[0], -0x123456789)
        self.api.GetForegroundWindow.return_value = 123
        self.assertEqual(self.event(0x28)[0], -0x123456789)
        self.assertEqual(self.actions, [])

    def test_null_and_non_action_events_never_dereference(self):
        for code, message, address in [(0, 0x100, 0), (-1, 0x100, 1),
                                       (1, 0x100, 1), (0, 0x999, 1)]:
            with self.subTest(code=code, message=message, address=address):
                self.api.CallNextHookEx.reset_mock()
                self.assertEqual(self.service._callback_ref(code, message, address), -0x123456789)
                self.api.CallNextHookEx.assert_called_once_with(None, code, message, address)
        self.assertEqual(self.actions, [])

    def test_declared_forwarding_uses_native_conversion_without_overflow(self):
        # 原生调用目标仍是内存桩，验证真实 ctypes 转换而非 Mock 的宽松参数接收。
        calls = []
        def forward(handle, code, message, address):
            calls.append((handle, code, message, address))
            return -0x123456789
        api = self.api.CallNextHookEx
        prototype = ctypes.WINFUNCTYPE(api.restype, *api.argtypes)
        sink = prototype(forward)
        native = ctypes.CFUNCTYPE(ctypes.c_int)(ctypes.cast(sink, ctypes.c_void_p).value)
        native.argtypes, native.restype = api.argtypes, api.restype
        with patch.object(self.api, "CallNextHookEx", native):
            result, address = self.event()
            self.assertEqual(result, -0x123456789)
            self.assertEqual(calls, [(None, 0, 0x100, address)])
            high_message = 0xFEDCBA9876543210
            self.assertEqual(self.service._callback_ref(-1, high_message, -0x123456789), -0x123456789)
            self.assertEqual(calls[-1], (None, -1, high_message, -0x123456789))

    def test_release_flag_does_not_claim_a_new_hotkey(self):
        self.modifiers = {0x5B}
        self.assertEqual(self.event(0x26, 0x100, 0x80)[0], -0x123456789)
        self.assertEqual(self.actions, [])
        self.assertEqual(self.service._pressed, set())

    def test_hotkey_repeat_and_owned_release(self):
        for win, arrow, action in [(0x5B, 0x26, "win_up"), (0x5C, 0x28, "win_down")]:
            self.modifiers = {win}
            self.actions.clear()
            self.api.CallNextHookEx.reset_mock()
            self.assertEqual(self.event(arrow)[0], 1)
            self.assertEqual(self.event(arrow)[0], 1)
            self.assertEqual(self.actions, [action])
            self.modifiers.clear()
            self.assertEqual(self.event(arrow, 0x101, 0x80)[0], 1)
            self.api.CallNextHookEx.assert_not_called()
            self.assertEqual(self.event(arrow, 0x101, 0x80)[0], -0x123456789)

    def test_stop_owns_full_handle_and_callback_lifetime(self):
        callback = self.service._callback_ref
        def unhook(handle):
            self.assertEqual(handle, 0xFEDCBA9876543210)
            self.assertIs(self.service._callback_ref, callback)
            self.assertEqual(self.event()[0], -0x123456789)
            return 1
        self.api.UnhookWindowsHookEx.side_effect = unhook
        self.service.start(123)
        self.api.SetWindowsHookExW.assert_called_once()
        self.service.stop()
        self.service.stop()
        self.api.UnhookWindowsHookEx.assert_called_once()
        self.assertIsNone(self.service._callback_ref)

    def test_unhook_failure_retains_callback_and_forwards(self):
        callback = self.service._callback_ref
        self.api.UnhookWindowsHookEx.return_value = 0
        with self.assertRaises(OSError):
            self.service.stop()
        self.assertIs(self.service._callback_ref, callback)
        self.assertEqual(self.event()[0], -0x123456789)
        self.assertFalse(self.service.start(123))
        self.api.SetWindowsHookExW.assert_called_once()
        self.api.UnhookWindowsHookEx.return_value = 1

    def test_registration_failure_has_no_active_callback(self):
        self.service.stop()
        self.api.SetWindowsHookExW.return_value = None
        with self.assertRaises(OSError):
            self.service.start(123)
        self.assertFalse(self.service._running)
        self.assertIsNone(self.service._hook)
        self.assertIsNone(self.service._callback_ref)

    def test_ui_dispatch_is_queued(self):
        class Receiver(QObject):
            @Slot(str)
            def receive(receiver, action):
                self.actions.append("queued_" + action)
        receiver = Receiver()
        self.service.actionGained.connect(receiver.receive, Qt.QueuedConnection)
        self.modifiers = {0x5B}
        self.event(0x26)
        self.assertEqual(self.actions, ["win_up"])
        self.app.processEvents()
        self.assertEqual(self.actions, ["win_up", "queued_win_up"])

    def test_old_untyped_ctypes_conversion_reproduces_callback_error(self):
        # 仅调用内存中的 C 回调桩，保留未声明 argtypes 的旧转换行为。
        prototype = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_int,
                                       ctypes.c_size_t, ctypes.c_ssize_t)
        sink = prototype(lambda *args: 0)
        untyped = ctypes.CFUNCTYPE(ctypes.c_int)(ctypes.cast(sink, ctypes.c_void_p).value)
        info = self.module._KBDLLHOOKSTRUCT(vkCode=0x41)
        with self.assertRaisesRegex(ctypes.ArgumentError, "(int too long|convert)"):
            untyped(None, 0, 0x100, ctypes.addressof(info))
        callback = self.module.WindowControlHotkeys._HOOKPROC(
            lambda code, message, address: untyped(None, code, message, address))
        errors = io.StringIO()
        with redirect_stderr(errors):
            callback(0, 0x100, ctypes.addressof(info))
        self.assertIn("Exception ignored on calling ctypes callback function", errors.getvalue())
        self.assertIn("argument 4", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
