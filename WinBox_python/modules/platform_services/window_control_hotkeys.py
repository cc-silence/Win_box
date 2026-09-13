"""无边框窗口的 Win+Up/Win+Down 窗口控制服务。

WinBox 使用 Qt.FramelessWindowHint，没有系统非客户区，Aero 贴靠热键
（Win+上下左右）对这类窗口不生效。本模块用 WH_KEYBOARD_LL 低层键盘钩子
补上 Win+Up(最大化)/Win+Down(还原或最小化)，仅在主窗口处于前台且
Win 键单独按下时接管，其他场景原样放行，不影响其他应用的贴靠。
"""

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal


WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_KEYUP = 0x0101
WM_SYSKEYUP = 0x0105
HC_ACTION = 0
LLKHF_UP = 0x0080

VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_UP = 0x26
VK_DOWN = 0x28
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class WindowControlHotkeys(QObject):
    """监听前台无边框窗口的 Win+Up/Win+Down 组合键。

    参数：parent 是主窗口，作为信号接收者的生命周期参照。
    返回值：start() 返回是否成功安装钩子。
    副作用：在 Qt 主线程安装低层键盘钩子，复用 Qt 消息循环；stop() 卸载。
    调用限制：只在 Windows 的 Qt 主线程启动和停止；动作接收者须使用排队连接。
    """

    actionGained = Signal(str)

    _HOOKPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        ctypes.c_int,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hwnd = None
        self._user32 = None
        self._hook = None
        self._callback_ref = None
        self._running = False
        self._pressed = set()

    def start(self, hwnd):
        """安装钩子并返回是否成功；重复调用安全。"""
        if not sys.platform.startswith("win"):
            return False
        if self._hook:
            return self._running
        app = QCoreApplication.instance()
        if app is None or QThread.currentThread() != app.thread() or self.thread() != app.thread():
            raise RuntimeError("Window hotkeys require the Qt application thread")
        self._hwnd = int(hwnd)
        if not self._hwnd:
            raise ValueError("Window hotkeys require a nonzero window handle")
        # 独立 DLL 对象避免其他模块覆盖签名；LPARAM/LRESULT/HHOOK 均为指针宽度。
        user32 = self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, self._HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        self._callback_ref = self._HOOKPROC(self._hook_proc)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._callback_ref, None, 0)
        if not self._hook:
            self._callback_ref = None
            raise ctypes.WinError(ctypes.get_last_error())
        self._running = True
        app.aboutToQuit.connect(self.stop)
        return True

    def stop(self):
        """仅卸载本实例的钩子；失败保留句柄和回调，避免原生悬空指针。"""
        if not self._hook:
            return
        if QThread.currentThread() != self.thread():
            raise RuntimeError("Window hotkeys must stop on their owning Qt thread")
        self._running = False
        if not self._user32.UnhookWindowsHookEx(self._hook):
            raise ctypes.WinError(ctypes.get_last_error())
        self._hook = None
        self._callback_ref = None
        self._pressed.clear()
        QCoreApplication.instance().aboutToQuit.disconnect(self.stop)

    def _hook_proc(self, n_code, w_param, l_param):
        """钩子回调：命中前台无边框窗口的 Win+Up/Win+Down 时返回 1 并派发。"""
        if not self._running:
            return self._call_next(n_code, w_param, l_param)
        if n_code == HC_ACTION and l_param and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, WM_SYSKEYUP):
            info = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
            if w_param in (WM_KEYUP, WM_SYSKEYUP) or info.flags & LLKHF_UP:
                if info.vkCode in self._pressed:
                    self._pressed.remove(info.vkCode)
                    return 1
                return self._call_next(n_code, w_param, l_param)
            if info.vkCode in self._pressed:
                return 1
            key = self._match_windows_key(info.vkCode)
            if key is not None:
                self.actionGained.emit(key)
                self._pressed.add(info.vkCode)
                return 1
        return self._call_next(n_code, w_param, l_param)

    def _match_windows_key(self, vk_code):
        """仅在前台是目标窗口且只按 Win 键时识别方向键。"""
        if vk_code not in (VK_UP, VK_DOWN):
            return None
        if self._hwnd is None:
            return None
        foreground = self._user32.GetForegroundWindow()
        if foreground != self._hwnd:
            return None
        get_async = self._user32.GetAsyncKeyState
        win_pressed = (get_async(VK_LWIN) & 0x8000) or (get_async(VK_RWIN) & 0x8000)
        if not win_pressed:
            return None
        if get_async(VK_CONTROL) & 0x8000 or get_async(VK_SHIFT) & 0x8000 or get_async(VK_MENU) & 0x8000:
            return None
        return "win_up" if vk_code == VK_UP else "win_down"

    def _call_next(self, n_code, w_param, l_param):
        return self._user32.CallNextHookEx(None, n_code, w_param, l_param)
