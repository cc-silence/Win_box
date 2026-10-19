"""Windows 系统清理接口；回收站使用系统 API，驱动和更新交由系统界面审核。"""
import ctypes
from ctypes import wintypes
from functools import lru_cache
import os
from pathlib import Path
import shutil
import subprocess
import time

class _RecycleInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]

@lru_cache(maxsize=1)
def _shell():
    """缓存系统 API 签名，不扫描其他用户的回收站。"""
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    shell.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_RecycleInfo)]
    shell.SHQueryRecycleBinW.restype = ctypes.c_long
    shell.SHEmptyRecycleBinW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.DWORD]
    shell.SHEmptyRecycleBinW.restype = ctypes.c_long
    return shell

def recycle_snapshot():
    """只读当前用户全部驱动器回收站的数量和逻辑大小。"""
    info = _RecycleInfo()
    info.cbSize = ctypes.sizeof(info)
    result = _shell().SHQueryRecycleBinW(None, ctypes.byref(info))
    if result < 0:
        raise OSError("无法读取回收站，Windows 错误：" + hex(result & 0xffffffff))
    return {"count": int(info.i64NumItems), "size": int(info.i64Size)}

def empty_recycle(expected):
    """确认后清空；扫描后总量变化则拒绝，不把新增文件悄悄纳入。"""
    before = recycle_snapshot()
    if before != expected:
        raise ValueError("回收站内容已变化，请重新扫描并确认。")
    result = _shell().SHEmptyRecycleBinW(None, None, 1 | 2 | 4)
    if result < 0:
        raise OSError("回收站清理未完成，Windows 错误：" + hex(result & 0xffffffff))
    after = recycle_snapshot()
    return {"count": max(0, before["count"]-after["count"]), "size": max(0, before["size"]-after["size"])}

def open_system_cleanup():
    """用户主动点击后启动系统审核窗口；不会自动勾选或删除任何内容。"""
    executable = Path(os.environ.get("SystemRoot", "C:/Windows"))/"System32/cleanmgr.exe"
    if not executable.is_file():
        raise FileNotFoundError("此 Windows 未提供磁盘清理，请到系统设置中的存储和临时文件查看。")
    shell = _shell()
    shell.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    shell.ShellExecuteW.restype = ctypes.c_void_p
    result = shell.ShellExecuteW(None, "runas", str(executable), "/d "+os.environ.get("SystemDrive", "C:"), None, 1)
    if not result or result <= 32:
        raise OSError("未能打开系统清理，可能取消了管理员授权，请重试。")

def uv_executable():
    """仅使用已经安装的 uv.exe，不下载或执行缓存里的文件。"""
    candidate = shutil.which("uv.exe")
    if not candidate:
        raise FileNotFoundError("未找到 uv.exe，请先安装 uv 并加入 PATH；不会直接删除 uv 缓存。")
    return candidate

def _uv_run(arguments, cancel, timeout=120):
    """调用 uv 自身的锁和清理流程；有限等待，取消时收尾本次子进程。"""
    from tempfile import TemporaryFile
    env = dict(os.environ, UV_LOCK_TIMEOUT="5", NO_COLOR="1")
    with TemporaryFile() as output:
        process = subprocess.Popen([uv_executable(), *arguments], stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic()+timeout
            while process.poll() is None:
                if cancel.wait(0.05):
                    raise InterruptedError("uv 缓存清理已取消；再次扫描查看剩余内容。")
                if time.monotonic() > deadline:
                    raise TimeoutError("uv 缓存操作超时，请结束其他 uv 任务后重试。")
            output.seek(0)
            text = output.read(65536).decode("utf-8", errors="replace").strip()
            if process.returncode:
                raise OSError("uv 缓存操作失败：" + text[-2000:])
            return text
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)

def uv_cache_path(cancel):
    """由 uv 返回真实缓存位置，拒绝网络位置和非绝对路径。"""
    path = _uv_run(["cache", "dir"], cancel, 10)
    if not os.path.isabs(path) or path.startswith(("//", "\\\\")):
        raise ValueError("uv 返回的缓存路径无效。")
    return Path(path)

def prune_uv(cancel):
    """仅清理 uv 判断为未使用的缓存，不执行强制忽略锁选项。"""
    return _uv_run(["cache", "prune"], cancel)
