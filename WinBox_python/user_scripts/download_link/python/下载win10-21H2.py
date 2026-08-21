"""获取 Windows 10 21H2 月度累积更新下载链接。

本包装脚本统一委托给下载Windows更新.py，避免单独维护一套宽松的
Catalog 解析逻辑而误选其他 Windows 版本、架构或 .NET 更新。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    """透传架构参数并返回通用脚本的真实退出码。"""
    script_path = Path(__file__).with_name("下载Windows更新.py")
    command = [sys.executable, str(script_path), "--version", "Windows 10 21H2", *sys.argv[1:]]
    return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
