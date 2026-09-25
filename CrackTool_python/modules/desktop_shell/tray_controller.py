"""WinBox 系统托盘控制器。"""

from PySide6.QtWidgets import QMenu, QSystemTrayIcon
from modules.desktop_shell.application_identity import APP_DISPLAY_NAME


class TrayController:
    """提供主窗口隐藏、恢复和显式退出的系统托盘入口。

    参数：main_window 是 WinBox 主窗口；icon 是应用图标；exit_callback 执行真正退出。
    返回值：实例通过 available 表示托盘是否可用。
    副作用：创建系统托盘图标和菜单；不直接停止下载引擎。
    调用限制：控制器必须被主窗口长期持有，避免 Qt 对象被垃圾回收。
    """

    def __init__(self, icon, show_callback, exit_callback, parent=None):
        """创建托盘图标、恢复动作和显式退出动作。"""
        self.show_callback = show_callback
        self.available = QSystemTrayIcon.isSystemTrayAvailable()
        self.tray_icon = None
        if not self.available:
            return
        self.tray_icon = QSystemTrayIcon(icon, parent)
        self.tray_icon.setToolTip(APP_DISPLAY_NAME)
        self.menu = QMenu()
        show_action = self.menu.addAction("显示 " + APP_DISPLAY_NAME)
        exit_action = self.menu.addAction("退出 " + APP_DISPLAY_NAME)
        show_action.triggered.connect(self.show_main_window)
        exit_action.triggered.connect(exit_callback)
        self.tray_icon.setContextMenu(self.menu)
        self.tray_icon.activated.connect(self._on_activated)
        self.tray_icon.show()

    def show_main_window(self):
        """恢复隐藏或最小化的主窗口并请求置前。"""
        self.show_callback()

    def close(self):
        """释放托盘图标和菜单。"""
        if self.tray_icon: self.tray_icon.hide(); self.tray_icon.deleteLater(); self.tray_icon = None
        if getattr(self, "menu", None): self.menu.deleteLater(); self.menu = None

    def _on_activated(self, reason):
        """单击或双击托盘图标时恢复主窗口。"""
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_main_window()
