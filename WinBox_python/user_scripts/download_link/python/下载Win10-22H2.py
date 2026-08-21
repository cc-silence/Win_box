"""获取 Windows 10 22H2 月度累积更新下载链接。

本包装脚本只声明目标版本，具体的 Catalog 筛选、微软 Support KB 发布类型核验
和 WinBox JSON 输出都由下载Windows更新.py 统一处理，避免不同 Windows 版本的
下载规则逐渐分叉。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    """透传架构参数并返回通用脚本的真实退出码。

    参数来自 WinBox 传入的 ``--arch`` 等命令行参数；此函数不会写入配置或下载文件。
    """
    script_path = Path(__file__).with_name("下载Windows更新.py")
    command = [sys.executable, str(script_path), "--version", "Windows 10 22H2", *sys.argv[1:]]
    return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
