"""获取 Windows 10 1809 月度累积更新下载链接。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    """调用通用严格筛选脚本，并原样返回其退出码。"""
    script_path = Path(__file__).with_name("下载Windows更新.py")
    return subprocess.run(
        [sys.executable, str(script_path), "--version", "Windows 10 1809", *sys.argv[1:]],
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
