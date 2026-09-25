"""CPU 计算线程的调度策略；不降低 UI 或整个进程的优先级。"""

import ctypes
import sys
from threading import current_thread, local, main_thread

_worker_state = local()


def prepare_cpu_worker():
    """每个池线程仅初始化一次；仅调整 CPU 调度，保留检查点的正常 I/O 优先级。"""
    if getattr(_worker_state, "prepared", False):
        return
    if current_thread() is main_thread():
        raise RuntimeError("CPU 计算优先级只能在专属后台线程设置。")
    if sys.platform == "win32":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentThread.argtypes = []
        kernel.GetCurrentThread.restype = wintypes.HANDLE
        kernel.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
        kernel.SetThreadPriority.restype = wintypes.BOOL
        # LOWEST 只影响当前计算线程；不用后台 I/O 模式，避免拖慢安全保存。
        if not kernel.SetThreadPriority(kernel.GetCurrentThread(), -2):
            raise ctypes.WinError(ctypes.get_last_error())
    _worker_state.prepared = True
