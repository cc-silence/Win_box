"""桌面快捷方式创建服务。

集中管理 Windows 桌面快捷方式的创建逻辑，避免同一 PowerShell 脚本散落在多处。
"""
import subprocess
import sys
from pathlib import Path

from modules.platform_services.runtime import subprocess_creationflags


def create_winbox_shortcut():
    """在用户桌面创建 WinBox 快捷方式。

    返回值：dict，包含以下字段：
        - "exists": 快捷方式已存在（未重复创建）
        - "success": 快捷方式创建成功
        - "path": 快捷方式完整路径
        - "error": 失败时的错误信息
    副作用：可能在桌面写入 .lnk 文件；会在无可见控制台窗口的后台调用 powershell.exe。
    """
    desktop = Path.home() / "Desktop"
    link_path = desktop / "WinBox.lnk"

    if link_path.exists():
        return {"exists": True, "success": False, "path": link_path, "error": ""}

    # 定位 WinBox 入口：优先 exe（打包版），否则 main.py（源码版）
    main_py = Path(__file__).resolve().parent.parent.parent / "main.py"
    exe_path = Path(sys.executable) if getattr(sys, "frozen", False) else None
    target = str(exe_path) if exe_path and exe_path.is_file() else str(main_py)
    # 打包版必须从 WinBox.exe 所在目录启动，保证主题和图标的相对路径稳定。
    working_dir = str(exe_path.parent if exe_path else main_py.parent)

    ps_script = (
        f"$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{link_path}'); "
        f"$s.TargetPath = '{target}'; "
        f"$s.WorkingDirectory = '{working_dir}'; "
        f"$s.Save()"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            timeout=10,
            # 首次启动确认和设置页都通过本函数创建快捷方式。使用统一平台启动参数，
            # 避免 GUI 程序调用 PowerShell 时闪出黑色控制台窗口。
            creationflags=subprocess_creationflags(),
        )
    except Exception as error:
        return {"exists": False, "success": False, "path": link_path, "error": str(error)}

    if link_path.is_file():
        return {"exists": False, "success": True, "path": link_path, "error": ""}
    return {"exists": False, "success": False, "path": link_path, "error": "创建快捷方式失败，请手动检查权限或路径。"}


def open_folder_in_explorer(directory):
    """在资源管理器中打开指定目录，目录不存在时自动创建。

    返回值：无。
    副作用：可能创建目录并打开资源管理器窗口。
    """
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtCore import QUrl

    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def select_file_in_explorer(filename):
    """校验现有文件后以 Explorer 原生参数定位；不创建或回退到其他目录。"""

    from PySide6.QtCore import QProcess

    path = Path(filename).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"文件不存在：{path}，请重新选择文件。")
    process = QProcess()
    process.setProgram("explorer.exe")
    # Explorer 的逗号是命令语法，必须与带引号的路径连续传入。
    process.setNativeArguments(f'/select,"{path}"')
    started, _pid = process.startDetached()
    if not started:
        raise OSError(f"无法打开文件所在位置：{path}，请检查资源管理器。")
