"""将 VMware 本地内部构建号转换为 WinBox 使用的 Release 名称。

VMware 的 vmware.exe 文件版本使用 ``25.0.1 build-25219725`` 这类内部格式，
而下载源使用 ``25H2u1``、``26H1`` 等发布名称。此脚本读取标准安装路径的文件版本，
依据构建号映射为发布名称，使本地版本与下载脚本的线上版本可直接比较。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path


VMWARE_EXE_PATHS = (
    Path(r"C:\Program Files\VMware\VMware Workstation\vmware.exe"),
    Path(r"C:\Program Files (x86)\VMware\VMware Workstation\vmware.exe"),
)

# 发布名称与文件构建号不是可推导的数学规则。新 Release 发布时需要补充这里，不能把
# 25.0.1 之类内部版本号错误猜成 H2/H1 发布名称。
RELEASE_NAME_BY_BUILD = {
    "25219725": "25H2u1",
    "25388281": "26H1",
    "25688693": "26H1u1",
    # 统一下载项中的固定版本使用各主版本最后的 Windows 安装包。
    "24832109": "17",
    "20904516": "16.2.5",
    "17171714": "15.5.7",
}


def output_json(payload: dict, exit_code: int = 0) -> None:
    """输出版本检测结果。

    参数 payload 是 WinBox 可解析的数据，exit_code 是脚本退出码。返回值：无。
    副作用：向标准输出写入 UTF-8 JSON 并结束进程，输出前不能打印其他文字。
    """

    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()
    os._exit(exit_code)


def find_vmware_exe() -> Path | None:
    """查找 VMware 的标准安装程序路径。

    返回值是第一个存在的 vmware.exe 路径；未安装或安装在非标准目录时返回 None。
    副作用：只读取文件是否存在，不启动 VMware、不修改文件。
    """

    return next((path for path in VMWARE_EXE_PATHS if path.is_file()), None)


def read_file_version(exe_path: Path) -> str | None:
    """读取 vmware.exe 的 Windows 文件版本字符串。

    参数 exe_path 是已存在的 VMware 可执行文件。返回值为版本资源文本，例如
    ``25.0.1 build-25219725``；读取失败时返回 None。副作用：调用 PowerShell 读取文件元数据，
    不会启动 VMware。
    """

    # -Command 后附加参数不会稳定传入 PowerShell 的 $args，因此把路径按 PowerShell
    # 单引号规则转义后直接写入命令；标准 VMware 路径不含用户输入。
    escaped_path = str(exe_path).replace("'", "''")
    command = f"(Get-Item -LiteralPath '{escaped_path}').VersionInfo.FileVersion"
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


def release_name(file_version: str) -> str:
    """从 VMware 内部文件版本返回对应的发布名称。

    参数 file_version 是 vmware.exe 的文件版本资源。返回值为已知构建号对应的 Release 名称；
    未知构建号保留原始版本文本，避免错误地把未知版本标记为已支持的发布版本。副作用：无。
    """

    match = re.search(r"build[-\s]*(\d+)", file_version, flags=re.IGNORECASE)
    if match:
        mapped = RELEASE_NAME_BY_BUILD.get(match.group(1))
        if mapped:
            return mapped
    return file_version


def main() -> None:
    """执行 VMware 本地版本检测并输出统一后的 Release 名称。

    返回值：无。副作用：读取标准安装目录中的 vmware.exe 文件版本，输出 JSON；没有安装或
    无法读取时输出失败信息，WinBox 会显示未检测到本地版本。
    """

    exe_path = find_vmware_exe()
    if exe_path is None:
        output_json({"success": False, "error": "未找到 VMware Workstation 安装程序。"}, 1)
    file_version = read_file_version(exe_path)
    if file_version is None:
        output_json({"success": False, "error": f"无法读取 VMware 文件版本：{exe_path}"}, 1)
    output_json({"success": True, "version": release_name(file_version)})


if __name__ == "__main__":
    main()
