"""Windows 文件句柄清理：核对文件身份和最终路径后才标记删除。"""
import ctypes
from ctypes import wintypes as w
import os
from functools import lru_cache

def within(path, root):
    """按 Windows 路径比较是否属于给定目录；跨盘和非法路径返回假。"""
    try:
        return os.path.commonpath((os.path.abspath(path), os.path.abspath(root))).casefold() == os.path.abspath(root).casefold()
    except (ValueError, OSError):
        return False

class _Info(ctypes.Structure):
    _fields_ = [("attributes", w.DWORD), ("created", w.FILETIME), ("accessed", w.FILETIME),
                ("modified", w.FILETIME), ("volume", w.DWORD), ("size_high", w.DWORD),
                ("size_low", w.DWORD), ("links", w.DWORD), ("index_high", w.DWORD), ("index_low", w.DWORD)]

@lru_cache(maxsize=1)
def _kernel32():
    """原生函数签名仅初始化一次，避免逐文件重复加载 DLL。"""
    if os.name != "nt":
        raise OSError("系统清理仅支持 Windows")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    k.CreateFileW.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.GetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.POINTER(_Info)]
    k.GetFinalPathNameByHandleW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD]
    k.SetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    return k

def delete_unchanged(path, root, expected, protected):
    """只删除扫描时的同一个普通文件，拒绝重解析点、越界、硬链接及扫描后变动。"""
    k = _kernel32()
    handle = k.CreateFileW(str(path), 0x10000 | 0x80, 1, None, 3, 0x02000000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = _Info()
        if not k.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & (0x400 | 0x10) or info.links != 1:
            raise ValueError("文件为链接或目录，已跳过")
        buf = ctypes.create_unicode_buffer(32768)
        n = k.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
        if not n or n >= len(buf):
            raise ValueError("无法核对文件最终路径")
        final = buf.value
        if final.startswith("\\\\?\\UNC\\"):
            final = "\\\\" + final[8:]
        elif final.startswith("\\\\?\\"):
            final = final[4:]
        if not within(final, root) or any(within(final, p) for p in protected):
            raise ValueError("文件路径已变化或属于保护目录")
        identity = (info.volume, (info.index_high << 32) | info.index_low,
                    (info.size_high << 32) | info.size_low,
                    (((info.modified.dwHighDateTime << 32) | info.modified.dwLowDateTime) - 116444736000000000) * 100)
        if identity != tuple(expected):
            raise ValueError("文件自扫描后已变化，请重新扫描")
        disposition = ctypes.c_ubyte(1)
        if not k.SetFileInformationByHandle(handle, 4, ctypes.byref(disposition), 1):
            raise ctypes.WinError(ctypes.get_last_error())
        return identity[2]
    finally:
        k.CloseHandle(handle)
