"""获取 Windows 11 23H2 月度累积更新下载链接。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _write_utf8(stream, text: str) -> None:
    """将通用脚本输出按 UTF-8 原样转发到当前进程流。

    参数：stream 是 stdout 或 stderr；text 是已按 UTF-8 解码的子脚本文本。
    返回值：无。
    副作用：向标准输出或标准错误写入数据。优先写入二进制缓冲区，避免 Windows GBK
    控制台无法编码 JSON 中的特殊字符而把本应展示的失败结果变成包装脚本异常。
    """
    if not text:
        return
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        buffer.write(text.encode("utf-8", errors="replace"))
        return
    stream.write(text)


def main() -> int:
    """调用通用严格筛选脚本，并转发其输出和退出码。

    返回值：通用脚本的真实退出码。
    副作用：把通用脚本的 JSON 标准输出和错误输出原样写回当前包装脚本，确保 WinBox
    能解析失败诊断；不修改配置或下载文件。
    """
    script_path = Path(__file__).with_name("下载Windows更新.py")
    result = subprocess.run(
        [sys.executable, str(script_path), "--version", "Windows 11 23H2", *sys.argv[1:]],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    _write_utf8(sys.stdout, result.stdout or "")
    _write_utf8(sys.stderr, result.stderr or "")
    return result.returncode


if __name__ == "__main__":
    # 通用脚本的 JSON 已由 main() 转发。刷新后直接结束进程，避免某些脚本宿主或调试器
    # 把正常的非零 SystemExit 误显示为 Python 异常堆栈。
    exit_code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(exit_code)
