"""本地版本提取器。

主要作用：从本地 EXE 版本资源、控制台命令输出或文本文件中提取当前版本号。

输入参数：EXE 路径、文本文件路径、正则表达式或手动版本字符串。

返回值：返回版本号字符串，无法提取时返回 None。

副作用：`from_cli()` 会短暂启动控制台型 exe 并隐藏窗口；其他方法只读文件，
不修改配置、不操作 UI。
"""

import re
from pathlib import Path


class LocalVersionExtractor:
    """从本地 EXE 或文件中提取当前版本号。"""

    @staticmethod
    def _clean_version_text(text):
        """清理 Windows 版本资源字符串中的尾随空白和 NUL 字符。"""

        cleaned = str(text or "").replace("\x00", "").strip()
        if re.fullmatch(r"\d+(?:\s*,\s*\d+)+", cleaned):
            return ".".join(part.strip() for part in cleaned.split(","))
        return cleaned

    @staticmethod
    def _is_console_exe(exe_path):
        """判断 PE 文件是否为控制台子系统。"""

        try:
            import struct
            path = Path(exe_path)
            with path.open("rb") as file:
                file.seek(0x3C)
                pe_offset = struct.unpack("<I", file.read(4))[0]
                file.seek(pe_offset)
                if file.read(4) != b"PE\0\0":
                    return False
                file.seek(pe_offset + 4 + 20 + 0x44)
                subsystem = struct.unpack("<H", file.read(2))[0]
                return subsystem == 3  # IMAGE_SUBSYSTEM_WINDOWS_CUI
        except (OSError, struct.error):
            return False

    @staticmethod
    def from_exe(exe_path):
        """从 EXE/DLL 的版本资源中提取版本号，不启动目标进程。"""

        path = Path(exe_path)
        if not path.exists() or not path.is_file():
            return None
        try:
            import ctypes
            from ctypes import wintypes

            class VsFixedFileInfo(ctypes.Structure):
                """Windows VS_FIXEDFILEINFO 结构，只取文件版本相关字段。"""
                _fields_ = [
                    ("dwSignature", wintypes.DWORD),
                    ("dwStrucVersion", wintypes.DWORD),
                    ("dwFileVersionMS", wintypes.DWORD),
                    ("dwFileVersionLS", wintypes.DWORD),
                    ("dwProductVersionMS", wintypes.DWORD),
                    ("dwProductVersionLS", wintypes.DWORD),
                    ("dwFileFlagsMask", wintypes.DWORD),
                    ("dwFileFlags", wintypes.DWORD),
                    ("dwFileOS", wintypes.DWORD),
                    ("dwFileType", wintypes.DWORD),
                    ("dwFileSubtype", wintypes.DWORD),
                    ("dwFileDateMS", wintypes.DWORD),
                    ("dwFileDateLS", wintypes.DWORD),
                ]

            size = ctypes.windll.version.GetFileVersionInfoSizeW(str(path), None)
            if size == 0:
                return None
            buffer = ctypes.create_string_buffer(size)
            if not ctypes.windll.version.GetFileVersionInfoW(str(path), 0, size, buffer):
                return None

            lplpBuffer = ctypes.c_void_p()
            puLen = wintypes.UINT(0)

            if (
                ctypes.windll.version.VerQueryValueW(
                    buffer, "\\VarFileInfo\\Translation",
                    ctypes.byref(lplpBuffer), ctypes.byref(puLen),
                )
                and lplpBuffer.value
            ):
                entry_count = puLen.value // 4
                translations = (wintypes.DWORD * entry_count).from_address(lplpBuffer.value)
                for i in range(entry_count):
                    raw = translations[i]
                    lang = raw & 0xFFFF
                    charset = (raw >> 16) & 0xFFFF
                    subblock = f"\\StringFileInfo\\{lang:04X}{charset:04X}\\FileVersion"
                    if ctypes.windll.version.VerQueryValueW(
                        buffer, subblock,
                        ctypes.byref(lplpBuffer), ctypes.byref(puLen),
                    ) and lplpBuffer.value:
                        result = LocalVersionExtractor._clean_version_text(
                            ctypes.wstring_at(lplpBuffer.value, puLen.value)
                        )
                        if result:
                            return result

            for subblock in (
                "\\StringFileInfo\\040904B0\\FileVersion",
                "\\StringFileInfo\\040904E4\\FileVersion",
                "\\StringFileInfo\\080404B0\\FileVersion",
                "\\StringFileInfo\\080404E4\\FileVersion",
                "\\StringFileInfo\\040404B0\\FileVersion",
                "\\StringFileInfo\\040404E4\\FileVersion",
            ):
                if ctypes.windll.version.VerQueryValueW(
                    buffer, subblock,
                    ctypes.byref(lplpBuffer), ctypes.byref(puLen),
                ) and lplpBuffer.value:
                    result = LocalVersionExtractor._clean_version_text(
                        ctypes.wstring_at(lplpBuffer.value, puLen.value)
                    )
                    if result:
                        return result

            if ctypes.windll.version.VerQueryValueW(
                buffer, "\\",
                ctypes.byref(lplpBuffer), ctypes.byref(puLen),
            ) and lplpBuffer.value:
                fixed = ctypes.cast(lplpBuffer.value, ctypes.POINTER(VsFixedFileInfo)).contents
                if fixed.dwSignature == 0xFEEF04BD:
                    parts = (
                        fixed.dwFileVersionMS >> 16,
                        fixed.dwFileVersionMS & 0xFFFF,
                        fixed.dwFileVersionLS >> 16,
                        fixed.dwFileVersionLS & 0xFFFF,
                    )
                    return ".".join(str(part) for part in parts)
        except Exception:
            pass
        return None

    @staticmethod
    def from_cli(exe_path):
        """运行 exe --version / version 命令获取版本号。"""

        path = Path(exe_path)
        if not path.exists() or not path.is_file():
            return None
        if not LocalVersionExtractor._is_console_exe(path):
            return None
        import subprocess
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags = subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        for arg in ("--version", "version", "-version"):
            try:
                proc = subprocess.run(
                    [str(path), arg],
                    capture_output=True, text=True,
                    timeout=5,
                    startupinfo=startupinfo,
                    creationflags=flags,
                )
                output = proc.stdout or proc.stderr or ""
                m = re.search(r"((?:\d+\.)+\d+)", output.strip())
                if m:
                    return m.group(1)
            except subprocess.TimeoutExpired:
                continue
            except (FileNotFoundError, OSError):
                continue
        return None

    @staticmethod
    def from_file(file_path, pattern):
        """从文本文件中用正则提取版本号。"""

        path = Path(file_path)
        if not path.exists() or not path.is_file():
            return None
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            match = re.search(pattern, text)
            if match:
                return match.group(1).strip()
        except (OSError, re.error):
            pass
        return None

    @staticmethod
    def from_manual(version_str):
        """验证并返回手动填写的版本号。"""

        text = str(version_str or "").strip()
        if not text:
            return None
        if re.search(r"\d", text):
            return text
        return None
