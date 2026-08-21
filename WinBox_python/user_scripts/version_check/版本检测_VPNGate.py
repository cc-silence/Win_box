"""获取 VPN Gate 本地安装版本的构建号。

VPN Gate 可能安装在 WinBox 默认的 ``C:\software``，也可能安装在 Windows 的
Program Files 目录。本脚本会依次搜索常见位置；找不到时输出失败 JSON，不抛出
SystemExit 堆栈，避免脚本宿主把正常的“未安装”显示成异常。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path


def output_json(payload: dict, exit_code: int = 0) -> None:
    """输出版本检测 JSON 并结束脚本。

    参数 payload 是 WinBox 可解析的结果，exit_code 是脚本退出码。副作用：写 stdout
    并结束进程；不会抛出 Python SystemExit 堆栈。
    """

    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()
    os._exit(exit_code)


def candidate_exe_paths() -> list[Path]:
    """返回 VPN Gate 常见安装路径，并去除重复项。

    返回值是候选 vpncmgr_x64.exe 路径列表。副作用：只读取环境变量，不访问文件系统。
    """

    roots = [
        Path(r"C:\software\VPN Gate"),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "VPN Gate",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "SoftEther VPN Client",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "VPN Gate",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "SoftEther VPN Client",
    ]
    paths = []
    seen = set()
    for root in roots:
        path = root / "vpncmgr_x64.exe"
        key = str(path).casefold()
        if key not in seen:
            paths.append(path)
            seen.add(key)
    return paths


def find_installed_exe() -> Path | None:
    """查找已安装的 VPN Gate 管理器 EXE。"""

    return next((path for path in candidate_exe_paths() if path.is_file()), None)


def read_file_version(exe_path: Path) -> str | None:
    """读取 EXE 文件版本，例如 ``4.44.9807``。"""

    escaped = str(exe_path).replace("'", "''")
    command = f"(Get-Item -LiteralPath '{escaped}').VersionInfo.FileVersion"
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    version = result.stdout.strip()
    return version or None


def main() -> None:
    """检测 VPN Gate 版本并输出构建号。"""

    exe_path = find_installed_exe()
    if exe_path is None:
        output_json({
            "success": False,
            "name": "VPN Gate",
            "error": "未找到 VPN Gate 客户端。已检查 C:\\software、Program Files 和 Program Files (x86) 常见目录。",
        }, 1)

    file_version = read_file_version(exe_path)
    if not file_version:
        output_json({
            "success": False,
            "name": "VPN Gate",
            "error": f"无法读取 VPN Gate 文件版本：{exe_path}",
        }, 1)

    match = re.search(r"(\d+)$", file_version)
    if not match:
        output_json({
            "success": False,
            "name": "VPN Gate",
            "error": f"无法从文件版本解析构建号：{file_version}",
        }, 1)

    output_json({
        "success": True,
        "name": "VPN Gate",
        "version": match.group(1),
        "source": str(exe_path),
    })


if __name__ == "__main__":
    main()
