"""Windows 独立伪控制台进程；键盘输入交给 ConPTY，不借用用户控制台。"""

import ctypes
import os
import subprocess
from threading import Thread
from ctypes import wintypes as wt


class ConsoleProcess:
    """提供执行器需要的管道和有界 wait/kill；调用方持续排空输出并显式 close。"""

    def __init__(self, args, cwd, *, columns=240):
        import msvcrt

        if type(columns) is not int or not 240 <= columns <= 8192:
            raise ValueError("Invalid pseudo-console width")

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel = kernel
        self._handle = None
        self._console = wt.HANDLE()
        self.stdin = self.stdout = None
        self.returncode = None
        self._console_closer = None

        class Coord(ctypes.Structure):
            _fields_ = [("X", wt.SHORT), ("Y", wt.SHORT)]

        class StartupInfo(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("reserved", wt.LPWSTR), ("desktop", wt.LPWSTR),
                        ("title", wt.LPWSTR), ("x", wt.DWORD), ("y", wt.DWORD),
                        ("xSize", wt.DWORD), ("ySize", wt.DWORD), ("xChars", wt.DWORD),
                        ("yChars", wt.DWORD), ("fill", wt.DWORD), ("flags", wt.DWORD),
                        ("show", wt.WORD), ("reservedSize", wt.WORD), ("reservedPtr", ctypes.c_void_p),
                        ("stdin", wt.HANDLE), ("stdout", wt.HANDLE), ("stderr", wt.HANDLE)]

        class StartupInfoEx(ctypes.Structure):
            _fields_ = [("startup", StartupInfo), ("attributes", ctypes.c_void_p)]

        class ProcessInfo(ctypes.Structure):
            _fields_ = [("process", wt.HANDLE), ("thread", wt.HANDLE), ("pid", wt.DWORD), ("tid", wt.DWORD)]

        signatures = {
            "CreatePipe": ([ctypes.POINTER(wt.HANDLE), ctypes.POINTER(wt.HANDLE), ctypes.c_void_p, wt.DWORD], wt.BOOL),
            "CreatePseudoConsole": ([Coord, wt.HANDLE, wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)], ctypes.c_long),
            "ClosePseudoConsole": ([wt.HANDLE], None),
            "InitializeProcThreadAttributeList": ([ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_size_t)], wt.BOOL),
            "UpdateProcThreadAttribute": ([ctypes.c_void_p, wt.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p], wt.BOOL),
            "DeleteProcThreadAttributeList": ([ctypes.c_void_p], None),
            "CreateProcessW": ([wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL, wt.DWORD,
                                ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(StartupInfoEx), ctypes.POINTER(ProcessInfo)], wt.BOOL),
            "CloseHandle": ([wt.HANDLE], wt.BOOL),
            "WaitForSingleObject": ([wt.HANDLE, wt.DWORD], wt.DWORD),
            "GetExitCodeProcess": ([wt.HANDLE, ctypes.POINTER(wt.DWORD)], wt.BOOL),
            "TerminateProcess": ([wt.HANDLE, wt.UINT], wt.BOOL),
        }
        for name, (arguments, result) in signatures.items():
            try:
                function = getattr(kernel, name)
            except AttributeError as exc:
                raise OSError("Windows 不支持独立伪控制台；GPU 后端需要 Windows 10 1809 或更新版本。") from exc
            function.argtypes, function.restype = arguments, result

        incoming, writer, reader, outgoing = (wt.HANDLE() for _ in range(4))
        attributes = None
        initialized = False
        try:
            self._require(kernel.CreatePipe(ctypes.byref(incoming), ctypes.byref(writer), None, 0))
            self._require(kernel.CreatePipe(ctypes.byref(reader), ctypes.byref(outgoing), None, 0))
            code = kernel.CreatePseudoConsole(Coord(columns, 40), incoming, outgoing, 0, ctypes.byref(self._console))
            if code < 0:
                raise OSError(f"创建独立伪控制台失败：HRESULT 0x{code & 0xffffffff:08x}")
            size = ctypes.c_size_t()
            kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            attributes = ctypes.create_string_buffer(size.value)
            self._require(kernel.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)))
            initialized = True
            self._require(kernel.UpdateProcThreadAttribute(attributes, 0, 0x20016, self._console,
                                                           ctypes.sizeof(wt.HANDLE), None, None))
            startup = StartupInfoEx()
            startup.startup.cb = ctypes.sizeof(startup)
            # 防止 Windows 将父进程重定向的标准句柄复制进来（terminal #11276）。
            startup.startup.flags = 0x100
            startup.attributes = ctypes.cast(attributes, ctypes.c_void_p)
            info = ProcessInfo()
            command = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(arg) for arg in args]))
            self._require(kernel.CreateProcessW(str(args[0]), command, None, None, False, 0x80000,
                                                None, str(cwd), ctypes.byref(startup), ctypes.byref(info)))
            self._handle, self.pid = info.process, info.pid
            kernel.CloseHandle(info.thread)
            fd = msvcrt.open_osfhandle(writer.value, os.O_WRONLY | os.O_BINARY)
            writer.value = None
            self.stdin = os.fdopen(fd, "wb", buffering=0)
            fd = msvcrt.open_osfhandle(reader.value, os.O_RDONLY | os.O_BINARY)
            reader.value = None
            self.stdout = os.fdopen(fd, "rb")
        except Exception:
            if self._handle:
                self.kill()
                self.wait(timeout=10)
            self.close()
            raise
        finally:
            if initialized:
                kernel.DeleteProcThreadAttributeList(attributes)
            for handle in (incoming, writer, reader, outgoing):
                if handle.value:
                    kernel.CloseHandle(handle)

    @staticmethod
    def _require(ok):
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

    def poll(self):
        return self._wait(0)

    def _wait(self, milliseconds):
        if self.returncode is not None:
            return self.returncode
        code = self._kernel.WaitForSingleObject(self._handle, milliseconds)
        if code == 258:
            return None
        self._require(code == 0)
        result = wt.DWORD()
        self._require(self._kernel.GetExitCodeProcess(self._handle, ctypes.byref(result)))
        self.returncode = result.value
        return self.returncode

    def wait(self, timeout):
        result = self._wait(max(0, int(timeout * 1000)))
        if result is None:
            raise subprocess.TimeoutExpired("console process", timeout)
        return result

    def kill(self):
        if self.poll() is None:
            self._require(self._kernel.TerminateProcess(self._handle, 1))

    def close_console(self):
        """进程退出后关闭终端，使输出泵收到 EOF；必须保持输出泵仍在读取。"""
        if self._console.value:
            handle = self._console.value
            self._console.value = None
            # ClosePseudoConsole 与输出读取必须并行，否则终端刷新可能阻塞双方。
            self._console_closer = Thread(target=self._kernel.ClosePseudoConsole, args=(handle,),
                                         name="WinBoxConsoleClose", daemon=True)
            self._console_closer.start()

    def close(self):
        """释放本次进程句柄和管道，调用前必须完成进程退出与输出排空。"""
        self.close_console()
        if self._console_closer is not None:
            self._console_closer.join(timeout=2)
            if self._console_closer.is_alive():
                raise TimeoutError("独立伪控制台未完成关闭，请检查本次进程与输出读取。")
            self._console_closer = None
        for stream in (self.stdin, self.stdout):
            if stream is not None:
                stream.close()
        if self._handle:
            self._kernel.CloseHandle(self._handle)
            self._handle = None
