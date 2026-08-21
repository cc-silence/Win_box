"""WinBox 轻量后台启动入口。

本模块只创建 QApplication、常驻运行时、托盘和已启用常驻功能。它不导入 main.py，
因此开机后台启动不会加载主窗口、下载页、更新页或设置页；用户需要完整界面时才延迟导入。
"""

from modules.desktop_shell.application_bootstrap import run_desktop_application


def run_background():
    """启动仅包含常驻功能的 WinBox 进程。

    返回值是 QApplication 事件循环退出码。副作用：创建托盘、热键和已启用常驻功能；
    不创建 MainWindow。托盘或快捷命令请求主界面时，工厂函数才导入 main.MainWindow。
    """
    def create_main_window(runtime):
        """按需加载完整主界面，并把常驻运行时注入窗口。"""
        from main import MainWindow

        return MainWindow(runtime)

    # 工厂本身延迟导入 main.py，后台启动不会加载主窗口、页面和设置模块。
    return run_desktop_application(create_main_window, background=True)
