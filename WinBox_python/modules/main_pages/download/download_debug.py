"""下载链路临时诊断日志（定位打包版“没有获取到下载链接”问题，定位后删除）。

只在本模块被 download_operations / download_check_coordinator 调用，写入
%LOCALAPPDATA%\\WinBox\\download_debug.log；任何异常都不允许影响正常下载流程。
"""

import os
import time

_log_path = None


def _target():
    global _log_path
    if _log_path is None:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        _log_path = os.path.join(base, "WinBox", "download_debug.log")
    return _log_path


def log(message):
    try:
        mark = time.strftime("%H:%M:%S")
        with open(_target(), "a", encoding="utf-8") as fh:
            fh.write(f"[{mark}] {message}\n")
    except Exception:
        pass