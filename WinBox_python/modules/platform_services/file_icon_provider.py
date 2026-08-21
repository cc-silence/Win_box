"""跨平台文件图标入口，Windows 下优先使用 Qt 的系统文件图标。"""

from pathlib import Path

from PySide6.QtCore import QFileInfo
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFileIconProvider


class FileIconProvider:
    """读取文件、文件夹或 EXE 的系统图标并缓存。

    QFileIconProvider 在 Windows 上会请求 Shell 图标，因此 EXE 默认显示其内嵌应用图标。
    输入参数：path 是已解析的本地路径。
    返回值：QIcon；无法读取时返回空图标，由调用方显示兜底图标。
    副作用：只填充进程内缓存，不修改用户文件。
    """

    def __init__(self):
        """创建 Qt 系统图标提供器和路径缓存。"""
        self._provider = QFileIconProvider()
        self._cache = {}

    def icon_for_path(self, path):
        """返回指定路径的系统图标；缓存键包含路径和最后修改时间。"""
        target = Path(path)
        try:
            stamp = target.stat().st_mtime_ns if target.exists() else -1
        except OSError:
            stamp = -1
        key = (str(target).lower(), stamp)
        if key not in self._cache:
            self._cache[key] = self._provider.icon(QFileInfo(str(target))) if target.exists() else QIcon()
        return self._cache[key]

    def clear_cache(self):
        """释放已缓存的系统文件图标。

        快捷命令待机时调用；不会影响已绘制到当前控件上的图标，后续访问时会按需重新从
        Windows Shell 获取图标。
        """
        self._cache.clear()
