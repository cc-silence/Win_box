"""Windows 电源动作的后台执行入口。"""

import ctypes
import subprocess
from ctypes import wintypes

from .runtime import is_windows, subprocess_creationflags


def perform_power_action(action):
    """执行已选择的电源动作，核对返回值；调用方必须在后台线程运行。"""
    if not is_windows():
        raise OSError("当前系统不支持 Windows 电源操作。")
    if action == "shutdown":
        subprocess.run(["shutdown", "/s", "/t", "60"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=15, creationflags=subprocess_creationflags())
        return "已安排 60 秒后关机，可用 shutdown /a 取消。"
    if action not in {"sleep", "hibernate"}:
        raise ValueError("未知电源动作。")
    power = ctypes.WinDLL("powrprof", use_last_error=True)
    suspend = power.SetSuspendState
    suspend.argtypes = [wintypes.BOOLEAN, wintypes.BOOLEAN, wintypes.BOOLEAN]
    suspend.restype = wintypes.BOOLEAN
    if not suspend(action == "hibernate", False, False):
        raise ctypes.WinError(ctypes.get_last_error())
    return "电源动作已完成。"
