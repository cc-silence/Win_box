"""只验证标题栏与原生窗口，不启动主窗口后台功能，不修改真实配置。"""

import ctypes
from ctypes import wintypes
from configparser import ConfigParser
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QMainWindow
from main import MainWindow
from modules.ui_main import Ui_MainWindow
from modules.ui_functions import UIFunctions
from modules.config_manager import ConfigManager
from .resident_runtime import ResidentRuntime


class Shell(MainWindow):
    """复用真实标题栏和关闭事件；透明测试窗口不显示内容。"""
    def __init__(self):
        QMainWindow.__init__(self)
        self.current_theme_name = "默认主题"
        self._runtime_disposing = False
        self._window_control_hotkeys = None
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        UIFunctions.uiDefinitions(self)
        self.resize(1000, 650)
        self.setWindowOpacity(0)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        config = ConfigParser()
        config.read_dict(ConfigManager.DEFAULTS)
        self.config_manager = SimpleNamespace(load=lambda: config)
        r = SimpleNamespace(main_window=self, _exiting=False, _tray_resident_requested=False, activityChanged=Mock(),
            tray_controller=SimpleNamespace(available=True),
            _timer=Mock(), has_features=lambda: False, _memory_optimization_enabled=lambda: True,
            _startup_firewall_presenter=SimpleNamespace(show_for=Mock(), done=True),
            idle_blockers=lambda: [], _standby_cleanup_milliseconds=lambda: 30000, exit_application=Mock())
        r.notify_activity_finished = lambda: ResidentRuntime.notify_activity_finished(r)
        r.request_hide_main_window = lambda window: ResidentRuntime.request_hide_main_window(r, window)
        self.runtime = r


class WindowControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.w = Shell()
        self.w.show()
        self.app.processEvents()

    def tearDown(self):
        self.w.hide()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(predicate())

    def test_buttons_taskbar_close_tray_and_reopen(self):
        w = self.w
        original = w.size()
        w.ui.maximizeRestoreAppBtn.click()
        self.wait_for(w.isMaximized)
        self.assertTrue(w.left_grip.isHidden())
        w.ui.maximizeRestoreAppBtn.click()
        self.wait_for(lambda: not w.isMaximized())
        self.assertEqual(w.size(), original)
        w.ui.minimizeAppBtn.click()
        self.wait_for(w.isMinimized)
        self.assertTrue(w.isVisible())
        w.runtime.notify_activity_finished()
        w.runtime._timer.start.assert_not_called()
        w.showNormal()
        w.ui.closeAppBtn.click()
        self.assertFalse(w.isVisible())
        self.assertTrue(w.runtime._tray_resident_requested)
        w.runtime.exit_application.assert_not_called()
        w.runtime._timer.start.assert_called_once_with(30000)
        ResidentRuntime.show_main_window(w.runtime)
        self.assertTrue(w.isVisible())

    def test_tray_unavailable_falls_back_to_taskbar(self):
        self.w.runtime.tray_controller.available = False
        self.w.ui.closeAppBtn.click()
        self.wait_for(self.w.isMinimized)
        self.assertTrue(self.w.isVisible())
        self.w.runtime.exit_application.assert_not_called()

    def test_keyboard_minimize_keeps_taskbar(self):
        self.w._on_window_control_hotkey("win_up")
        self.assertTrue(self.w.isMaximized())
        self.w._on_window_control_hotkey("win_down")
        self.assertFalse(self.w.isMaximized())
        self.w._on_window_control_hotkey("win_down")
        self.assertTrue(self.w.isMinimized())
        self.assertTrue(self.w.isVisible())

    def test_wgestures_native_calls(self):
        if self.app.platformName() != "windows":
            self.skipTest("Native HWND requires Windows QPA")
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongW.restype = ctypes.c_long
        u.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindowAsync.restype = wintypes.BOOL
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        w, hwnd = self.w, int(self.w.winId())
        style = u.GetWindowLongW(hwnd, -16) & 0xffffffff
        self.assertEqual(style & 0xb0000, 0xb0000)
        self.assertEqual(style & 0xc00000, 0)
        self.assertTrue(u.ShowWindowAsync(hwnd, 3))
        self.wait_for(w.isMaximized)
        self.assertTrue(UIFunctions.returStatus(w))
        self.assertTrue(w.left_grip.isHidden())
        self.assertTrue(u.ShowWindowAsync(hwnd, 1))
        self.wait_for(lambda: not w.isMaximized())
        self.assertFalse(w.left_grip.isHidden())
        self.assertTrue(u.ShowWindowAsync(hwnd, 3))
        self.wait_for(w.isMaximized)
        self.assertTrue(u.PostMessageW(hwnd, 0x112, 0xf020, 0))
        self.wait_for(w.isMinimized)
        self.assertTrue(w.isVisible())
        ResidentRuntime.show_main_window(w.runtime)
        self.wait_for(lambda: w.isMaximized() and not w.isMinimized())
        self.assertTrue(u.PostMessageW(hwnd, 0x112, 0xf060, 0))
        self.wait_for(lambda: not w.isVisible())
        w.runtime.exit_application.assert_not_called()


if __name__ == "__main__":
    unittest.main()
