"""Windows 电源动作的后台执行入口。"""

import ctypes
import subprocess
from contextlib import contextmanager
from ctypes import wintypes
from threading import Lock

from .runtime import is_windows, subprocess_creationflags

_POWER_LOCK = Lock()


def _native_error(operation, error=None):
    """保留原生错误原因，并标明失败的 API 或清理阶段。"""
    error = ctypes.get_last_error() if error is None else error
    return OSError(f"{operation} 失败：{ctypes.WinError(error)}")


class _BatteryScale(ctypes.Structure):
    _fields_ = [("Granularity", ctypes.c_uint32), ("Capacity", ctypes.c_uint32)]


class SystemPowerCapabilities(ctypes.Structure):
    """Windows SDK winnt.h 的 Windows 10+ 布局，76 字节；BOOLEAN 为单字节。"""

    _fields_ = [(name, ctypes.c_ubyte) for name in (
        "PowerButtonPresent SleepButtonPresent LidPresent SystemS1 SystemS2 SystemS3 "
        "SystemS4 SystemS5 HiberFilePresent FullWake VideoDimPresent ApmPresent UpsPresent "
        "ThermalControl ProcessorThrottle ProcessorMinThrottle ProcessorMaxThrottle "
        "FastSystemS4 Hiberboot WakeAlarmPresent AoAc DiskSpinDown HiberFileType "
        "AoAcConnectivitySupported").split()] + [
        ("spare3", ctypes.c_ubyte * 6),
        ("SystemBatteriesPresent", ctypes.c_ubyte),
        ("BatteriesAreShortTerm", ctypes.c_ubyte),
        ("BatteryScale", _BatteryScale * 3),
    ] + [(name, ctypes.c_uint32) for name in (
        "AcOnLineWake SoftLidWake RtcWake MinDeviceWakeState DefaultLowLatencyWake").split()]


def query_power_capabilities():
    """只读查询操作系统当前电源能力；查询失败抛错，不将未知判成不可用。"""
    if not is_windows():
        raise OSError("当前系统不支持 Windows 电源操作。")
    power = ctypes.WinDLL("powrprof", use_last_error=True)
    query = power.GetPwrCapabilities
    query.argtypes = [ctypes.POINTER(SystemPowerCapabilities)]
    query.restype = wintypes.BOOLEAN
    result = SystemPowerCapabilities()
    if not query(ctypes.byref(result)):
        raise _native_error("GetPwrCapabilities")
    return result


class _Luid(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _TokenPrivileges(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Luid", _Luid),
                ("Attributes", wintypes.DWORD)]


@contextmanager
def _shutdown_privilege():
    """临时启用当前有效令牌的关机权限，核实分配结果并恢复原权限。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.GetCurrentThread.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    advapi.OpenThreadToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL,
                                      ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenThreadToken.restype = wintypes.BOOL
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                       ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR,
                                           ctypes.POINTER(_Luid)]
    advapi.LookupPrivilegeValueW.restype = wintypes.BOOL
    advapi.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL,
        ctypes.POINTER(_TokenPrivileges), wintypes.DWORD,
        ctypes.POINTER(_TokenPrivileges), ctypes.POINTER(wintypes.DWORD)]
    advapi.AdjustTokenPrivileges.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not advapi.OpenThreadToken(kernel.GetCurrentThread(), 0x28, True, ctypes.byref(token)):
        error = ctypes.get_last_error()
        if error != 1008:  # ERROR_NO_TOKEN is the only process-token fallback.
            raise _native_error("OpenThreadToken", error)
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x28, ctypes.byref(token)):
            raise _native_error("OpenProcessToken")
    previous = _TokenPrivileges()
    changed = False
    try:
        desired = _TokenPrivileges(1, _Luid(), 2)
        if not advapi.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(desired.Luid)):
            raise _native_error("LookupPrivilegeValueW(SeShutdownPrivilege)")
        length = wintypes.DWORD()
        ctypes.set_last_error(0)
        success = advapi.AdjustTokenPrivileges(token, False, ctypes.byref(desired),
            ctypes.sizeof(previous), ctypes.byref(previous), ctypes.byref(length))
        error = ctypes.get_last_error()
        changed = bool(success)
        if not success or error:
            raise _native_error("AdjustTokenPrivileges 启用 SeShutdownPrivilege", error)
        yield
    finally:
        try:
            if changed:
                ctypes.set_last_error(0)
                restored = advapi.AdjustTokenPrivileges(token, False, ctypes.byref(previous), 0, None, None)
                error = ctypes.get_last_error()
                if not restored or error:
                    raise _native_error("AdjustTokenPrivileges 恢复 SeShutdownPrivilege", error)
        finally:
            if not kernel.CloseHandle(token):
                raise _native_error("CloseHandle(电源权限令牌)")


def perform_power_action(action, cancel_event=None, *, shutdown_delay=60):
    """后台执行动作，返回 UI 信息文本；取消事件可选，失败抛错且不重试。

    仅能力明确不可用时将休眠改为睡眠；不启用休眠或修改系统策略。
    """
    if not is_windows():
        raise OSError("当前系统不支持 Windows 电源操作。")
    if cancel_event is not None and cancel_event.is_set():
        return "电源动作已取消。"
    if action == "shutdown":
        if shutdown_delay not in (0, 60):
            raise ValueError("关机延时必须为 0 或 60 秒。")
        subprocess.run(["shutdown", "/s", "/t", str(shutdown_delay)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=15, creationflags=subprocess_creationflags())
        return "已提交关机请求。" if shutdown_delay == 0 else "已安排 60 秒后关机，可用 shutdown /a 取消。"
    if action not in {"sleep", "hibernate"}:
        raise ValueError("未知电源动作。")
    requested_action = action
    caps = query_power_capabilities()
    sleep_available = bool(caps.AoAc or caps.SystemS1 or caps.SystemS2 or caps.SystemS3)
    fallback = ""
    if action == "hibernate":
        if not caps.SystemS4:
            fallback = "系统不支持或已禁用 S4 休眠"
        elif not caps.HiberFilePresent or caps.HiberFileType == 0:
            fallback = "休眠文件未启用"
        elif caps.HiberFileType == 1:
            fallback = "当前为精简休眠文件，不支持完整休眠"
        elif caps.HiberFileType != 2:
            raise OSError("无法确认休眠文件类型，请检查 Windows 电源设置后重试。")
        if fallback:
            action = "sleep"
    if action == "sleep" and not sleep_available:
        raise OSError(f"{fallback + '；' if fallback else ''}当前系统睡眠不可用，请检查 Windows 电源设置和驱动。")
    power = ctypes.WinDLL("powrprof", use_last_error=True)
    suspend = power.SetSuspendState
    suspend.argtypes = [wintypes.BOOLEAN, wintypes.BOOLEAN, wintypes.BOOLEAN]
    suspend.restype = wintypes.BOOLEAN
    # False 保留已有唤醒事件，不会替键鼠启用设备唤醒；具体睡眠状态由 Windows 决定。
    suspend_args = (action == "hibernate", False, False)
    diagnostic = (
        f"requested={requested_action}; effective={action}; "
        f"SetSuspendState(bHibernate={suspend_args[0]}, bForce={suspend_args[1]}, "
        f"bWakeupEventsDisabled={suspend_args[2]}); "
        "GetPwrCapabilities: " + ", ".join(
            f"{name}={getattr(caps, name)}" for name in (
                "SystemS1", "SystemS2", "SystemS3", "SystemS4", "AoAc",
                "FastSystemS4", "HiberFilePresent", "HiberFileType"))
    )
    # 进程令牌可能被多个后台调用共享，权限调整与恢复必须成对串行。
    with _POWER_LOCK:
        if cancel_event is not None and cancel_event.is_set():
            return "电源动作已取消。"
        with _shutdown_privilege():
            if cancel_event is not None and cancel_event.is_set():
                return "电源动作已取消。"
            if not suspend(*suspend_args):
                raise _native_error(f"SetSuspendState({action}); {diagnostic}")
    notice = f"{fallback}，已自动改为睡眠。" if fallback else "电源 API 已返回成功。"
    return (f"{notice}\n电源诊断：{diagnostic}\n"
            "以上为请求参数和系统能力，不代表已核实实际睡眠状态或键鼠唤醒能力。")
