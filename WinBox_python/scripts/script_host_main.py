"""WinBox Python 脚本宿主可执行入口。

这个文件用于 PyInstaller 单独打包成 ``WinBoxScriptHost.exe``。主程序是无控制台
GUI 程序，不适合作为 stdout JSON 脚本宿主；因此检测更新和更新脚本在打包版中
统一调用这个小型控制台程序执行用户 ``.py`` 脚本。

调用方式：
``WinBoxScriptHost.exe 脚本.py 参数...``
"""

from __future__ import annotations

import sys

from scripts.python_script_host import run_python_script_file


if __name__ == "__main__":
    # 中文 Windows 控制台默认可能用 GBK 输出。主程序固定按 UTF-8 捕获脚本 JSON，
    # 所以宿主入口必须强制 stdout/stderr 为 UTF-8，避免中文备注污染 JSON 文本。
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(run_python_script_file(sys.argv[1:]))
