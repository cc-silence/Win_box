"""便携版运行目录可写性检查。"""

from __future__ import annotations

import os
from pathlib import Path


def check_portable_directory_writable(base_dir: Path) -> tuple[bool, str]:
    """检查 WinBox 程序目录是否可写。

    参数 base_dir 是 WinBox.exe 同级的便携运行目录。返回值为 (成功, 提示文本)。
    副作用：短暂创建并删除一个隐藏探测文件；不修改任何配置或用户数据。
    """

    probe = Path(base_dir) / f".winbox_write_probe_{os.getpid()}"
    try:
        probe.write_text("probe", encoding="ascii")
        probe.unlink(missing_ok=True)
        return True, ""
    except OSError as exc:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
        return False, (
            f"WinBox 程序目录不可写：{base_dir}\n\n"
            "WinBox 是便携版，设置、脚本、主题缓存和下载状态都需要写入程序目录。"
            "请把整个 WinBox 文件夹移动到当前用户有写权限的位置后再运行。\n\n"
            f"系统原因：{exc}"
        )
