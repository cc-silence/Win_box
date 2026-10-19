"""精确识别 npm 进程；共用 Node 程序不按名称批量结束。"""
import ctypes as C
from ctypes import wintypes as W
from functools import lru_cache
import hashlib
import ntpath
import os
import time


class _UnicodeString(C.Structure):
    _fields_=[('length',W.USHORT),('maximum',W.USHORT),('buffer',C.c_void_p)]


@lru_cache(maxsize=1)
def _native():
    kernel=C.WinDLL('kernel32',use_last_error=True)
    kernel.GetProcessTimes.argtypes=[W.HANDLE,*([C.POINTER(W.FILETIME)]*4)]
    kernel.GetProcessTimes.restype=W.BOOL
    kernel.LocalFree.argtypes=[C.c_void_p];kernel.LocalFree.restype=C.c_void_p
    nt=C.WinDLL('ntdll')
    nt.NtQueryInformationProcess.argtypes=[W.HANDLE,W.ULONG,C.c_void_p,W.ULONG,C.POINTER(W.ULONG)]
    nt.NtQueryInformationProcess.restype=C.c_long
    shell=C.WinDLL('shell32',use_last_error=True)
    shell.CommandLineToArgvW.argtypes=[W.LPCWSTR,C.POINTER(C.c_int)]
    shell.CommandLineToArgvW.restype=C.POINTER(W.LPWSTR)
    return kernel,nt,shell


def is_npm_entry(image,argv):
    """仅识别官方 npm/npx CLI 入口，不把参数中出现 npm 的普通脚本当 npm。"""
    if ntpath.basename(image).casefold()!='node.exe' or len(argv)<2:return False
    script=ntpath.normpath(argv[1]).casefold()
    return ntpath.isabs(script) and any(script.endswith('\\node_modules\\npm\\bin\\'+entry) for entry in ('npm-cli.js','npx-cli.js'))


def read_handle_identity(handle,image):
    """从同一进程句柄读取创建时间和入口；启动参数仅保存摘要，不输出原文。"""
    kernel,nt,shell=_native()
    times=[W.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(handle,*[C.byref(t) for t in times]):raise C.WinError(C.get_last_error())
    length=W.ULONG()
    nt.NtQueryInformationProcess(handle,60,None,0,C.byref(length))
    if not C.sizeof(_UnicodeString)<=length.value<=131072:raise OSError('Cannot query process command line')
    data=C.create_string_buffer(length.value)
    code=nt.NtQueryInformationProcess(handle,60,data,length.value,C.byref(length))
    if code<0:raise OSError('Cannot query process command line: '+hex(code & 0xffffffff))
    text=C.cast(data,C.POINTER(_UnicodeString)).contents
    start,end=C.addressof(data),C.addressof(data)+C.sizeof(data)
    if text.length%2 or not text.buffer or not start<=text.buffer<=text.buffer+text.length<=end:
        raise OSError('Invalid process command line buffer')
    line=C.wstring_at(text.buffer,text.length//2)
    count=C.c_int();args=shell.CommandLineToArgvW(line,C.byref(count))
    if not args:raise C.WinError(C.get_last_error())
    try:argv=[args[i] for i in range(count.value)]
    finally:kernel.LocalFree(C.cast(args,C.c_void_p))
    return dict(image=ntpath.normcase(image),created=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime,
                digest=hashlib.sha256(line.encode('utf-16-le')).hexdigest(),npm=is_npm_entry(image,argv))


def inspect_node(pid):
    from .cleanup_processes import _api
    api=_api();handle=api.OpenProcess(0x1000,False,int(pid))
    if not handle:raise C.WinError(C.get_last_error())
    try:
        path=C.create_unicode_buffer(32768);size=W.DWORD(len(path))
        if not api.QueryFullProcessImageNameW(handle,0,path,C.byref(size)):raise C.WinError(C.get_last_error())
        return read_handle_identity(handle,path.value)
    finally:api.CloseHandle(handle)


def cleanup_processes_for_names(names):
    """预检和扫描共用：确认非 npm 的 Node 不占用 npm 清理项，身份不明时保守跳过。"""
    from .process_service import list_processes_by_names
    result=[]
    for process in list_processes_by_names(names):
        if process['name'].casefold()!='node.exe':
            result.append(process);continue
        try:identity=inspect_node(process['pid'])
        except (OSError,ValueError):
            result.append(dict(process,npm_unknown=True));continue
        if identity['npm']:result.append(dict(process,npm_identity=identity))
    return result


def stop_confirmed_npm(targets,cancel):
    """仅结束用户确认的 PID，执行前在同一句柄复核创建时间、程序路径和启动摘要。"""
    from .cleanup_processes import _terminate_verified,_is_alive,_reason
    remaining,failures,diagnostics=[],[],[]
    deadline=time.monotonic()+8
    for process in targets:
        if cancel.is_set():raise InterruptedError('已取消关闭 npm 进程。')
        pid=int(process['pid']);identity=process['npm_identity']
        if not identity.get('npm') or process['name'].casefold()!='node.exe' or pid==os.getpid():
            raise ValueError('Unconfirmed npm process')
        label=f'npm (node.exe, PID {pid})'
        error=None
        if time.monotonic()<deadline:
            try:_terminate_verified(pid,'node.exe',min(2000,max(1,int((deadline-time.monotonic())*1000))),identity=identity)
            except (OSError,ValueError) as exc:
                error=_reason(exc)
                diagnostics.append(dict(pid=pid,name='node.exe',stage=getattr(exc,'stage','npm identity'),code=getattr(exc,'winerror',None),error=str(exc)))
        if _is_alive(pid):
            remaining.append(label);failures.append(label+'：'+(error or '进程仍在运行，请重新扫描。'))
    return dict(remaining=remaining,failures=failures,diagnostics=diagnostics)
