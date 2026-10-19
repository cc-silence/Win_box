"""清理专用进程关闭：核对映像和会话，按最终存活状态报告结果。"""
import ctypes
from ctypes import wintypes as w
from functools import lru_cache
import ntpath
import os
import time
from .process_service import list_processes_by_names

FORCE_NAMES = frozenset(("msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "vivaldi.exe", "opera.exe", "code.exe",
                         "signal.exe", "simplex.exe", "simplex-chat.exe"))

class ProcessCloseError(OSError):
    """保留失败阶段和原始错误码；中文摘要与诊断信息分开。"""
    def __init__(self, stage, code):
        super().__init__(code, stage)
        self.stage = stage
        self.winerror = code

@lru_cache(maxsize=1)
def _api():
    """原生接口仅初始化一次；所有进程句柄均在 finally 释放。"""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
    k.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,ctypes.POINTER(w.DWORD)]
    k.QueryFullProcessImageNameW.restype=w.BOOL
    k.ProcessIdToSessionId.argtypes=[w.DWORD,ctypes.POINTER(w.DWORD)]
    k.ProcessIdToSessionId.restype=w.BOOL
    k.GetExitCodeProcess.argtypes=[w.HANDLE,ctypes.POINTER(w.DWORD)]
    k.GetExitCodeProcess.restype=w.BOOL
    k.TerminateProcess.argtypes=[w.HANDLE,w.UINT];k.TerminateProcess.restype=w.BOOL
    k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD];k.WaitForSingleObject.restype=w.DWORD
    return k

def _handle_alive(k, handle):
    """查询失败时保守视为存活，不能把访问错误当作已经退出。"""
    code=w.DWORD()
    return not k.GetExitCodeProcess(handle,ctypes.byref(code)) or code.value==259

def _is_alive(pid):
    """最终复核只请求查询权限，不因缺少终止权限误判；拒绝访问时保留。"""
    k=_api()
    handle=k.OpenProcess(0x1000,False,pid)
    if not handle:
        return ctypes.get_last_error()!=87
    try:
        return _handle_alive(k,handle)
    finally:
        k.CloseHandle(handle)

def _terminate_verified(pid, expected_name, timeout_ms, identity=None):
    """核对同一打开句柄；每个失败阶段先区分已经退出与真正失败。"""
    if pid<=0 or pid==os.getpid():
        raise ValueError("拒绝结束无效进程或 WinBox 自身。")
    k=_api()
    handle=k.OpenProcess(0x1000|0x0001|0x00100000,False,pid)
    if not handle:
        error=ctypes.get_last_error()
        if error==87 or not _is_alive(pid):
            return
        raise ProcessCloseError("取得关闭权限",error)
    try:
        if not _handle_alive(k,handle):
            return
        current=w.DWORD(); target=w.DWORD()
        if not k.ProcessIdToSessionId(os.getpid(),ctypes.byref(current)) or not k.ProcessIdToSessionId(pid,ctypes.byref(target)):
            error=ctypes.get_last_error()
            if not _handle_alive(k,handle):
                return
            raise ProcessCloseError("核对 Windows 会话",error)
        if current.value!=target.value:
            raise ValueError("进程属于其他 Windows 会话，未结束。")
        path=ctypes.create_unicode_buffer(32768); length=w.DWORD(len(path))
        if not k.QueryFullProcessImageNameW(handle,0,path,ctypes.byref(length)):
            error=ctypes.get_last_error()
            if not _handle_alive(k,handle):
                return
            raise ProcessCloseError("核对程序身份",error)
        if ntpath.basename(path.value).casefold()!=expected_name.casefold():
            raise ValueError("进程身份已变化，未结束。")
        if identity is not None:
            from .cleanup_npm import read_handle_identity
            if read_handle_identity(handle,path.value) != identity or not identity.get("npm"):
                raise ValueError("npm 进程身份已变化，未关闭。")
        if k.WaitForSingleObject(handle,0)==0:
            return
        if not k.TerminateProcess(handle,1):
            error=ctypes.get_last_error()
            if not _handle_alive(k,handle):
                return
            raise ProcessCloseError("结束后台进程",error)
        if k.WaitForSingleObject(handle,timeout_ms)!=0:
            if not _handle_alive(k,handle):
                return
            raise TimeoutError("进程正在退出，但未在等待时限内完成，请稍后重新扫描。")
    finally:
        k.CloseHandle(handle)

def _reason(exc):
    """界面说明动作和建议，不把系统通用错误直译成硬件损坏。"""
    code=getattr(exc,"winerror",None)
    if code==5:
        return "Windows 拒绝关闭该后台进程；可能权限较高或受到保护。请手动结束，必要时以管理员身份重新打开 WinBox。"
    if code in (31,87):
        return "Windows 未能完成进程状态核对，复查后仍在运行；请稍后重试或手动结束。"
    if code is not None:
        return "Windows 未能完成“"+getattr(exc,"stage","关闭进程")+"”；请手动关闭软件后重新扫描。"
    return str(exc)

def stop_confirmed_software(names,cancel):
    """有限快照，不自动追杀新进程；只对最终仍存活的对象报告失败。"""
    names={str(n).casefold() for n in names}
    if not names or not names.issubset(FORCE_NAMES):
        raise ValueError("不支持强制结束这些安装工具，请自行完成或取消安装。")
    deadline=time.monotonic()+8
    attempts={}
    for proc in list_processes_by_names(names):
        if cancel.is_set():
            raise InterruptedError("已取消结束进程；部分进程可能已结束。")
        if time.monotonic()>=deadline:
            break
        try:
            _terminate_verified(int(proc["pid"]),proc["name"],min(2000,max(1,int((deadline-time.monotonic())*1000))))
        except (OSError,ValueError) as exc:
            attempts[(int(proc["pid"]),proc["name"].casefold())]=exc
    remaining=[p for p in list_processes_by_names(names) if _is_alive(int(p["pid"]))]
    failures=[]
    details=[]
    for proc in remaining:
        exc=attempts.get((int(proc["pid"]),proc["name"].casefold()))
        if exc is None:
            message="后台进程尚未退出或又重新启动；未自动反复结束，请稍后重试。"
        else:
            message=_reason(exc)
            details.append(dict(pid=int(proc["pid"]),name=proc["name"],stage=getattr(exc,"stage","核对进程"),
                                code=getattr(exc,"winerror",None),error=str(exc)))
        text=proc["name"]+"："+message
        if text not in failures:
            failures.append(text)
    return dict(remaining=sorted({p["name"] for p in remaining}),failures=failures,diagnostics=details)
