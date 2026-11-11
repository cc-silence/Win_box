"""复制并启动用户维护的外置更新脚本。"""
import filecmp
import hashlib
import shutil
import subprocess
from pathlib import Path

from modules.config_manager import resolve_portable_path
from scripts.python_script_host import build_python_script_command


def launch_external_script(download_path, config, name):
    """在安装包目录打开脚本；只确认进程已启动。"""
    raw = str(config.get("update_script", "") or "").strip()
    if not raw:
        return False, "未指定外置更新脚本。"
    source = resolve_portable_path(raw)
    package = Path(download_path)
    if not source.is_file() or source.suffix.lower() not in {".bat", ".cmd", ".py"}:
        return False, f"外置脚本不存在或格式不支持：{source}"
    if not package.is_file():
        return False, f"下载包不存在：{package}"
    try:
        folder = package.resolve().parent
        target = folder / source.name
        if source.resolve() != target.resolve():
            if target.exists() and not (target.is_file() and filecmp.cmp(source, target, shallow=False)):
                checksum = hashlib.sha256()
                with source.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        checksum.update(chunk)
                digest = checksum.hexdigest()[:12]
                target = folder / f"{source.stem}.WinBox-{digest}{source.suffix}"
            if not target.exists():
                try:
                    with source.open("rb") as src, target.open("xb") as dst:
                        try:
                            shutil.copyfileobj(src, dst)
                        except Exception:
                            dst.close()
                            target.unlink(missing_ok=True)
                            raise
                except FileExistsError:
                    pass
            if not target.is_file() or not filecmp.cmp(source, target, shallow=False):
                return False, f"同名脚本冲突，未覆盖现有文件：{target}"
        if target.suffix.lower() == ".py":
            command = build_python_script_command(target, [])
        else:
            command = "cmd.exe /d /s /c call " + subprocess.list2cmdline([str(target)])
        subprocess.Popen(command, cwd=str(folder), creationflags=subprocess.CREATE_NEW_CONSOLE)
        return True, f"{name}：外置脚本已打开，请在脚本窗口操作；更新结果以脚本为准。"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"外置脚本复制或启动失败：{exc}"
