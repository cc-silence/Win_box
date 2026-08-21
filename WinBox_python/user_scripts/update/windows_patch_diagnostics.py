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
