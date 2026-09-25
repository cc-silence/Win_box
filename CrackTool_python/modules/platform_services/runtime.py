"""运行平台基础工具。

主要作用：集中判断 WinBox 当前运行在哪个操作系统，并提供跨模块复用的
子进程启动参数。输入参数通常为空；返回值是平台名称、布尔判断或
``subprocess`` 可直接使用的参数值。不会修改文件、界面状态或配置数据。

注意：当前项目实际只实现 Windows 功能，本模块只是先把平台判断入口固定下来，
后续扩展 Linux 时优先在这里补充公共规则，而不是在业务代码里散落判断。
"""

import platform
import subprocess
from functools import lru_cache


WINDOWS = "windows"
LINUX = "linux"
MACOS = "macos"
UNKNOWN = "unknown"


@lru_cache(maxsize=1)
def current_os():
    """返回当前运行系统名称。

    输入参数：无。
    返回值：``windows``、``linux``、``macos`` 或 ``unknown``。
    副作用：无。

    这里统一使用小写稳定值，避免不同模块各自判断 ``sys.platform`` 或
    ``platform.system()`` 时写出不一致的字符串。
    """

    name = platform.system().lower()
    if name == "windows":
        return WINDOWS
    if name == "linux":
        return LINUX
    if name == "darwin":
        return MACOS
    return UNKNOWN


def is_windows():
    """判断 WinBox 当前是否运行在 Windows 上。无副作用。"""

    return current_os() == WINDOWS


def is_linux():
    """判断 WinBox 当前是否运行在 Linux 上。无副作用。"""

    return current_os() == LINUX


def subprocess_creationflags():
    """返回启动子进程时应使用的 ``creationflags``。

    输入参数：无。
    返回值：Windows 下优先返回 ``subprocess.CREATE_NO_WINDOW``，其他系统
    或不支持该常量时返回 0。
    副作用：无。

    这个函数用于收口 Windows 隐藏控制台窗口的细节。业务代码只关心
    “按当前平台安全启动子进程”，不要直接散落 ``CREATE_NO_WINDOW`` 判断。
    """

    if is_windows() and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return subprocess.CREATE_NO_WINDOW
    return 0
