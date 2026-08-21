"""Windows 登录启动项服务。"""

import os
import sys


RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "WinBox"


def set_enabled(enabled):
    """创建或删除当前用户的 WinBox 后台登录启动项。

    参数为真时写入 ``WinBox.exe --background``；为假时删除该项。
    返回 (success, message)，副作用仅限 HKCU Run 注册表项。
    """
    if not sys.platform.startswith("win"):
        return False, "当前平台不支持 Windows 登录启动项。"
    try:
        import winreg
        if getattr(sys, "frozen", False):
            command = f'"{sys.executable}" --background'
        else:
            main_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "main.py")
            command = f'"{sys.executable}" "{main_path}" --background'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True, ""
    except OSError as exc:
        return False, f"修改 Windows 登录启动项失败：{exc}"
