"""Windows 补丁更新脚本的纯诊断辅助函数。

本模块只处理外部命令输出、退出码和 MSU 文件类型，不执行安装、不写配置，也不访问界面。
由同目录 ``安装Windows补丁.py`` 导入，避免主脚本同时承担诊断细节和更新管线编排。
"""

from __future__ import annotations

from pathlib import Path
import subprocess


def command_output_summary(result: subprocess.CompletedProcess, limit: int = 1200) -> str:
    """提取外部命令输出的末尾关键行，供失败消息直接说明原因。

    参数：result 是已附带 stdout 内容的命令结果；limit 是摘要最大字符数。
    返回值：清理空行后的输出尾部；命令未输出内容时返回空字符串。
    副作用：无。完整输出由调用方写入本次工作目录日志，摘要只避免界面被大量 DISM 进度淹没。
    """
    output = str(getattr(result, "stdout", "") or "")
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return "；".join(lines[-8:])[-limit:]


def display_exit_code(exit_code: int) -> str:
    """以可理解形式显示外部程序退出码。

    参数：exit_code 是外部工具的返回值。
    返回值：普通数值直接转换为文本；Windows 可能把 -1 显示为无符号 4294967295，
    此时额外说明工具没有提供具体错误码。
    副作用：无。
    """
    try:
        exit_code = int(exit_code)
    except (TypeError, ValueError):
        return str(exit_code)
    if exit_code == -1:
        return "-1（工具未提供具体错误码）"
    if exit_code == 0xFFFFFFFF:
        return "4294967295（即 -1，工具未提供具体错误码）"
    return str(exit_code)


def is_legacy_cab_msu(msu_path: Path) -> bool:
    """判断 MSU 是否为 Expand 可以处理的传统 CAB 容器。

    参数：msu_path 是待安装的 MSU 文件。
    返回值：文件以 CAB 的 ``MSCF`` 标识开头时返回 True，否则返回 False。
    副作用：仅读取文件前四个字节。新版 MSU 或损坏下载包不应在 DISM 失败后盲目交给
    Expand，否则会用无意义的 -1 覆盖真正的 DISM 失败原因。
    """
    try:
        with msu_path.open("rb") as package_file:
            return package_file.read(4) == b"MSCF"
    except OSError:
        return False

def validate_external_package(path, expected, current_build, architecture, cancelled=lambda: False):
    """\u6821\u9a8c\u5916\u90e8 MSU \u7684\u547d\u540d\u3001\u5b8c\u6574\u6027\u548c\u5f53\u524d\u7cfb\u7edf\uff0c\u6700\u7ec8\u9002\u7528\u6027\u4ea4\u7ed9 Windows\u3002"""
    import hashlib
    import re
    match = re.fullmatch(
        r"windows(?:10|11)\.0-(kb\d{6,8})-(x64|x86)(?:_([a-f0-9]{40}|[a-f0-9]{64}))?\.msu",
        path.name, re.IGNORECASE)
    if not match:
        return False, "\u5916\u90e8\u8865\u4e01\u547d\u540d\u65e0\u6cd5\u8bc6\u522b\uff0c\u8bf7\u4fdd\u7559\u5fae\u8f6f\u539f\u59cb MSU \u6587\u4ef6\u540d"
    if str(current_build) != expected["build"] or match[2].lower() != architecture:
        return False, "\u5f53\u524d\u7cfb\u7edf\u7248\u672c\u3001\u66f4\u65b0\u9879\u6216\u8865\u4e01\u67b6\u6784\u4e0d\u5339\u914d"
    try:
        before = path.stat()
        if path.with_name(path.name + ".aria2").exists():
            return False, "\u5916\u90e8\u8865\u4e01\u5c1a\u672a\u4e0b\u8f7d\u5b8c\u6210"
        fingerprint = match[3]
        digest = hashlib.new("sha1" if fingerprint and len(fingerprint) == 40 else "sha256")
        with path.open("rb") as stream:
            header = stream.read(8)
            if not (header.startswith(b"MSCF") or header == b"MSWIM\0\0\0"):
                return False, "\u5916\u90e8\u8865\u4e01\u4e0d\u662f\u53ef\u8bc6\u522b\u7684 MSU \u6587\u4ef6"
            if fingerprint:
                digest.update(header)
                while True:
                    if cancelled():
                        return False, "\u8865\u4e01\u6821\u9a8c\u5df2\u53d6\u6d88"
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
        if fingerprint and digest.hexdigest().casefold() != fingerprint.casefold():
            return False, "\u5916\u90e8\u8865\u4e01\u5185\u5bb9\u4e0e\u6587\u4ef6\u540d\u6307\u7eb9\u4e0d\u7b26\uff0c\u53ef\u80fd\u4e0b\u8f7d\u4e0d\u5b8c\u6574\u6216\u5df2\u88ab\u4fee\u6539"
        after = path.stat()
        identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        if identity(before) != identity(after):
            return False, "\u8865\u4e01\u5728\u6821\u9a8c\u671f\u95f4\u53d1\u751f\u53d8\u5316\uff0c\u8bf7\u91cd\u8bd5"
    except OSError as error:
        return False, f"\u65e0\u6cd5\u8bfb\u53d6\u5916\u90e8\u8865\u4e01\uff1a{error}"
    return True, (f"\u5916\u90e8\u8865\u4e01 {match[1].upper()}\uff1a\u672c\u673a\u7248\u672c\u4e0e\u67b6\u6784\u68c0\u67e5\u901a\u8fc7\uff1b"
                  "\u6700\u7ec8\u9002\u7528\u6027\u7531 Windows \u5b89\u88c5\u5668\u6821\u9a8c")
