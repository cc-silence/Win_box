"""桌面快捷方式创建服务。

集中管理 Windows 桌面快捷方式的创建逻辑，避免同一 PowerShell 脚本散落在多处。
"""
import subprocess
import sys
from pathlib import Path



def desktop_shortcut_command(app_name, *, desktop=None, executable=None, frozen=None, source=None):
    """Build a hidden, bounded-by-caller shortcut command; never overwrite an existing link."""
    import base64
    from uuid import uuid4
    from PySide6.QtCore import QStandardPaths
    if sys.platform != "win32":
        raise OSError("Desktop shortcuts are supported on Windows only.")
    location = str(desktop) if desktop is not None else QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
    if not location:
        raise OSError("Windows did not return a desktop directory.")
    desktop_path = Path(location)
    if not desktop_path.is_dir():
        raise OSError(f"Desktop directory is unavailable: {desktop_path}")
    if not app_name or any(ch in app_name for ch in '\\/:*?"<>|'):
        raise ValueError("Invalid shortcut name.")
    link_path = desktop_path / (app_name + ".lnk")
    target = Path(executable or sys.executable).resolve()
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    arguments = ""
    staging = link_path.with_name(link_path.name + "." + uuid4().hex + ".lnk")
    working = target.parent
    if not is_frozen:
        entry = Path(source) if source is not None else Path(__file__).resolve().parents[2] / "main.py"
        if not entry.is_file():
            raise FileNotFoundError(entry)
        pythonw = target.with_name("pythonw.exe")
        if pythonw.is_file():
            target = pythonw
        arguments = subprocess.list2cmdline([str(entry.resolve())])
        working = entry.resolve().parent
    if not target.is_file():
        raise FileNotFoundError(target)
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"
    # Save a sibling temporary link, then publish with non-overwriting File.Move.
    script = (
        "$ErrorActionPreference='Stop'; "
        f"$dest={quote(link_path)}; "
        "if(Test-Path -LiteralPath $dest){exit 0}; "
        f"$temp={quote(staging)}; "
        "try { $ws=New-Object -ComObject WScript.Shell; "
        "$s=$ws.CreateShortcut($temp); "
        f"$s.TargetPath={quote(target)}; $s.Arguments={quote(arguments)}; "
        f"$s.WorkingDirectory={quote(working)}; $s.IconLocation={quote(str(target)+',0')}; "
        "$s.Save(); [System.IO.File]::Move($temp,$dest) } "
        "finally { if(Test-Path -LiteralPath $temp){Remove-Item -LiteralPath $temp -Force} }"
    )
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
               "-EncodedCommand", encoded]
    return link_path, command, staging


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
