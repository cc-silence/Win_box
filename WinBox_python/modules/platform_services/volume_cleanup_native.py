"""Windows 磁盘清理接口，只在隔离进程执行。"""
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import time
import uuid
import winreg

HANDLERS = {'internet_temp': 'Internet Cache Files', 'downloaded_programs': 'Downloaded Program Files',
            'delivery_cache': 'Delivery Optimization Files', 'system_updates': 'Update Cleanup',
            'defender_cleanup': 'Windows Defender', 'old_drivers': 'Device Driver Packages'}
REGISTRY = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches'
PTR, HR, U64 = C.c_void_p, C.c_long, C.c_ulonglong
GUID = C.c_ubyte * 16
UNKNOWN = '00000000-0000-0000-c000-000000000046'
CACHE = '8fce5227-04da-11d1-a004-00805f8abe06'
CACHE2 = '02b7e3ba-4db3-11d2-b2d9-00c04f8eec8c'
CALLBACK = '6e793361-73c6-11d0-8469-00aa00442901'


def guid(value):
    return GUID.from_buffer_copy(uuid.UUID(value).bytes_le)


def method(pointer, slot, result, *arguments):
    table = C.cast(pointer, C.POINTER(C.POINTER(PTR))).contents
    return C.WINFUNCTYPE(result, PTR, *arguments)(table[slot])


def check(code, action):
    if code < 0:
        raise OSError(f'{action}: Windows 0x{code & 0xffffffff:08X}')


class Progress:
    """原生回调：响应取消和期限，记录 Windows 确认的释放量。"""
    def __init__(self, cancel_path, timeout):
        self.cancel_path, self.deadline = Path(cancel_path), time.monotonic() + timeout
        self.freed, self.refs = 0, 1
        query = C.WINFUNCTYPE(HR, PTR, C.POINTER(GUID), C.POINTER(PTR))
        ref = C.WINFUNCTYPE(W.ULONG, PTR)
        scan = C.WINFUNCTYPE(HR, PTR, U64, W.DWORD, W.LPCWSTR)
        purge = C.WINFUNCTYPE(HR, PTR, U64, U64, W.DWORD, W.LPCWSTR)
        def query_interface(this, iid, output):
            output[0] = None
            if bytes(iid.contents) not in (bytes(guid(UNKNOWN)), bytes(guid(CALLBACK))):
                return -2147467262
            output[0] = C.addressof(self.object)
            self.refs += 1
            return 0
        def add_ref(this):
            self.refs += 1
            return self.refs
        def release(this):
            self.refs = max(0, self.refs - 1)
            return self.refs
        def scanning(this, size, flags, status):
            return self.status()
        def purging(this, freed, remaining, flags, status):
            self.freed = max(self.freed, int(freed))
            return self.status()
        self.functions = (query(query_interface), ref(add_ref), ref(release), scan(scanning), purge(purging))
        self.table = (PTR * 5)(*[C.cast(fn, PTR).value for fn in self.functions])
        class Object(C.Structure):
            _fields_ = [('table', C.POINTER(PTR))]
        self.object = Object(self.table)
        self.pointer = C.cast(C.pointer(self.object), PTR)

    def status(self):
        try:
            return -2147467260 if self.cancel_path.exists() or time.monotonic() >= self.deadline else 0
        except OSError:
            return -2147467260


def execute(key, operation, expected, cancel_path, timeout):
    """扫描只读；清理仅调用白名单处理器，执行前复核扫描快照。"""
    if key not in HANDLERS or operation not in ('scan', 'clean'):
        raise ValueError('Unsupported cleanup operation')
    if key in ('system_updates', 'old_drivers', 'delivery_cache', 'defender_cleanup') and not C.windll.shell32.IsUserAnAdmin():
        raise PermissionError('本项需要管理员权限，请以管理员身份重新打开 WinBox 后扫描。')
    ole = C.OleDLL('ole32')
    ole.CoInitializeEx.argtypes, ole.CoInitializeEx.restype = [PTR, W.DWORD], HR
    ole.CoCreateInstance.argtypes = [C.POINTER(GUID), PTR, W.DWORD, C.POINTER(GUID), C.POINTER(PTR)]
    ole.CoCreateInstance.restype = HR
    ole.CoTaskMemFree.argtypes = [PTR]
    check(ole.CoInitializeEx(None, 2), 'CoInitializeEx')
    pointer, initialized = PTR(), False
    callback = Progress(cancel_path, timeout)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REGISTRY + '\\' + HANDLERS[key],
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as registry:
            clsid = winreg.QueryValueEx(registry, None)[0]
            check(ole.CoCreateInstance(C.byref(guid(clsid)), None, 1, C.byref(guid(CACHE)), C.byref(pointer)), 'CoCreateInstance')
            extended = PTR()
            code = method(pointer, 0, HR, C.POINTER(GUID), C.POINTER(PTR))(pointer, C.byref(guid(CACHE2)), C.byref(extended))
            names = [PTR(), PTR(), PTR()]
            # SETTINGSMODE is forbidden: Initialize may delete during scan in that mode.
            flags = W.DWORD(0x80 if operation == 'clean' else 0)
            volume = os.environ.get('SystemDrive', 'C:') + '\\'
            try:
                if code >= 0:
                    result = method(extended, 8, HR, PTR, W.LPCWSTR, W.LPCWSTR,
                                    C.POINTER(PTR), C.POINTER(PTR), C.POINTER(PTR), C.POINTER(W.DWORD))(
                        extended, int(registry), volume, HANDLERS[key], *[C.byref(n) for n in names], C.byref(flags))
                else:
                    if code != -2147467262:
                        check(code, 'QueryInterface')
                    result = method(pointer, 3, HR, PTR, W.LPCWSTR, C.POINTER(PTR), C.POINTER(PTR), C.POINTER(W.DWORD))(
                        pointer, int(registry), volume, C.byref(names[0]), C.byref(names[1]), C.byref(flags))
                check(result, 'Initialize')
                initialized = True
            finally:
                for name in names:
                    if name.value:
                        ole.CoTaskMemFree(name)
                if extended:
                    method(extended, 2, W.ULONG)(extended)
            if result == 1:
                if operation == 'clean' and expected.get('size', 0):
                    raise ValueError('系统项目已变化，请重新扫描。')
                return dict(size=0, count=0, clsid=clsid, volume=volume, actionable=False)
            used = U64()
            code = method(pointer, 4, HR, C.POINTER(U64), PTR)(pointer, C.byref(used), callback.pointer)
            check(code, 'GetSpaceUsed')
            if callback.status():
                raise InterruptedError('系统清理已取消或超时，请重新扫描。')
            if code != 0 or used.value == 2**64 - 1:
                raise OSError('Windows 未能完成容量评估，请稍后重试。')
            snapshot = dict(size=int(used.value), count=0, clsid=clsid, volume=volume, actionable=bool(used.value))
            if operation == 'scan':
                return snapshot
            if expected != snapshot:
                raise ValueError('系统项目已变化，请重新扫描并确认。')
            aborted = False
            if used.value:
                code = method(pointer, 5, HR, U64, PTR)(pointer, used.value, callback.pointer)
                aborted = code == -2147467260
                if not aborted:
                    check(code, 'Purge')
            return dict(count=0, size=min(callback.freed, int(used.value)), cancelled=aborted,
                        note='Windows 回调确认的释放量；系统接口不提供文件数量。')
    finally:
        if pointer:
            if initialized:
                flags = W.DWORD()
                method(pointer, 7, HR, C.POINTER(W.DWORD))(pointer, C.byref(flags))
            method(pointer, 2, W.ULONG)(pointer)
        ole.CoUninitialize()
