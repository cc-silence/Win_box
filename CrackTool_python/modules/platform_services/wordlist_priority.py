"""字典子进程调度策略；仅子进程调用，不调整 GUI 或其他任务。"""

import os


def apply_wordlist_priority(mode):
    """设置并读取 Windows 当前子进程优先级；失败拒绝启动计算。"""
    classes = {"low": 0x40, "balanced": 0x4000, "high": 0x20}
    priority = classes[mode]
    if os.name != "nt":
        raise OSError("字典进程性能策略仅支持 Windows；请在 Windows 上运行。")
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.SetPriorityClass.restype = wintypes.BOOL
    kernel.GetPriorityClass.argtypes = (wintypes.HANDLE,)
    kernel.GetPriorityClass.restype = wintypes.DWORD
    handle = kernel.GetCurrentProcess()
    # 仅调 CPU；后台 I/O 会让顺序文件任务在普通磁盘访问下长时间饥饿。
    if not kernel.SetPriorityClass(handle, priority):
        raise ctypes.WinError(ctypes.get_last_error())
    actual = kernel.GetPriorityClass(handle)
    if actual != priority:
        raise OSError("无法核实字典子进程优先级；请检查系统进程权限后重试。")
    return actual
