"""本地 EXE 架构检测。

主要作用：从 PE 文件头读取 Machine 字段，判断本地 exe 是 x64 还是 x86。

输入参数：exe_path 是可执行文件绝对路径或可移植路径字符串。

返回值：返回 "x64"、"x86" 或 None（文件不存在、不可读或无法识别）。

副作用：只读文件头，不执行 exe，不调用系统命令，不修改配置或界面状态。

注意：ARM64 当前按 x64 返回，因为 WinBox 内部只区分 x64/x86 两类下载架构。
"""

import struct
from pathlib import Path


def detect_exe_architecture(exe_path: str) -> str | None:
    """从 PE 文件头读取 Machine 字段，判断 exe 是 x64 还是 x86。"""

    try:
        p = Path(exe_path)
        if not p.is_file():
            return None
        with open(p, "rb") as f:
            # e_lfanew 在 DOS 头偏移 0x3C 处，4 字节小端。
            f.seek(0x3C)
            dword = f.read(4)
            if len(dword) < 4:
                return None
            pe_offset = struct.unpack("<I", dword)[0]

            # Machine 字段在 PE 头偏移 +4 处，2 字节。
            f.seek(pe_offset + 4)
            word = f.read(2)
            if len(word) < 2:
                return None
            machine = struct.unpack("<H", word)[0]
    except Exception:
        return None

    if machine == 0x8664:      # IMAGE_FILE_MACHINE_AMD64
        return "x64"
    if machine == 0x014C:      # IMAGE_FILE_MACHINE_I386
        return "x86"
    if machine == 0xAA64:      # IMAGE_FILE_MACHINE_ARM64
        return "x64"
    return None
