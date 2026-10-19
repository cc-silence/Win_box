"""Bitvise SSH Client 更新脚本。

主要作用：
  1. 预创建并修正安装目录权限，避免官方安装器返回 108
     (Could not secure installation directory)。
  2. 使用 Bitvise 官方安装器执行静默安装。
  3. 把安装器 stdout/stderr 写入临时日志，便于 WinBox 界面只显示退出码时继续排查。

参数：
  sys.argv[1] = 下载好的 BvSshClient-Inst.exe 路径。
  sys.argv[2] = 安装目录；为空时使用 C:\software\Bitvise SSH Client。

副作用：
  会创建或修改安装目录 ACL，并执行官方安装器安装/更新 Bitvise SSH Client。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from diagnostic_paths import diagnostic_log_path
from bitvise_installer_result import installer_warning_message


DEFAULT_INSTALL_DIR = r"C:\software\Bitvise SSH Client"
LOG_PATH = diagnostic_log_path(None, "BitviseSSH_update.log")


def output_json(payload: dict, exit_code: int = 0) -> None:
    """输出 WinBox 可解析的 JSON，并用指定退出码结束脚本。"""
    print(json.dumps(payload, ensure_ascii=False), flush=True)
    sys.exit(exit_code)


def log(message: str) -> None:
    """同时输出到控制台和临时日志，保留安装器排错信息。"""
    print(message, flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as file:
            file.write(message + "\n")
    except OSError:
        pass


def run_command(command: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    """运行外部命令并记录输出。

    参数：
        command: 完整命令参数列表，不经过 shell，避免路径空格被误拆。
        timeout: 超时时间秒数。
    返回：
        subprocess.CompletedProcess，调用方根据 returncode 判断成功失败。
    副作用：
        将命令和输出写入日志文件。
    """
    log("运行命令：" + subprocess.list2cmdline(command))
    started = time.monotonic()
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
            timeout=timeout,
        )
    finally:
        log(f"\u547d\u4ee4\u8017\u65f6\uff1a{Path(command[0]).name}={time.monotonic() - started:.3f} \u79d2")
    if result.stdout:
        log(result.stdout.strip())
    if result.stderr:
        log(result.stderr.strip())
    log(f"退出码：{result.returncode}")
    return result


def prepare_install_dir(install_dir: Path) -> None:
    """预创建安装目录并设置稳定 ACL。

    Bitvise 安装器在自定义目录下会执行目录安全加固。当前 C:\software
    的继承权限较宽，安装器可能在 secure installation directory 阶段失败。
    这里先创建目录并断开继承，只保留系统、管理员、普通用户读取和当前用户修改权限，
    再交给官方安装器继续处理。
    """
    install_dir.mkdir(parents=True, exist_ok=True)
    username = os.environ.get("USERNAME", "")
    user_domain = os.environ.get("USERDOMAIN", "")
    current_user = f"{user_domain}\\{username}" if user_domain and username else ""

    grants = [
        "*S-1-5-18:(OI)(CI)F",
        "*S-1-5-32-544:(OI)(CI)F",
        "*S-1-5-32-545:(OI)(CI)RX",
    ]
    if current_user:
        grants.append(f"{current_user}:(OI)(CI)M")

    # 同一次递归设置原有授权，避免为每个用户重复遍历安装目录。
    commands = [
        ["icacls", str(install_dir), "/inheritance:d"],
        ["icacls", str(install_dir), "/grant", *grants, "/T"],
    ]

    for command in commands:
        result = run_command(command, timeout=60)
        if result.returncode != 0:
            raise RuntimeError(f"安装目录权限准备失败：{subprocess.list2cmdline(command)}")


def run_installer(installer_path: Path, install_dir: Path) -> str:
    """调用 Bitvise 官方安装器执行静默安装。"""
    command = [
        str(installer_path),
        f"-installDir={install_dir}",
        "-acceptEULA",
        "-force",
        "-noDesktopIcon=y",
        "-autoUpdates=0",
    ]
    result = run_command(command, timeout=600)
    if not 0 <= result.returncode <= 63:
        raise RuntimeError(f"Bitvise 安装器未能完成安装，退出码 {result.returncode}，日志：{LOG_PATH}")
    # 官方 -help-codes：1～63 表示安装完成但带警告，不使用 -exitZero 隐藏这些警告。
    return installer_warning_message(result.returncode, (result.stdout or "") + "\n" + (result.stderr or ""))


def main() -> None:
    """脚本入口：校验下载包、准备目录、运行官方安装器。"""
    global LOG_PATH
    workspace_text = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] not in ("", ".") else ""
    note_path = Path(workspace_text) / "winbox-update-note.txt" if workspace_text else None
    if note_path:
        note_path.unlink(missing_ok=True)
    if workspace_text:
        workspace = Path(workspace_text) / "bitvise"
        workspace.mkdir(parents=True, exist_ok=True)
        LOG_PATH = diagnostic_log_path(workspace, "BitviseSSH_update.log")

    if len(sys.argv) < 2:
        output_json({"success": False, "error": "缺少下载安装包路径参数"}, 1)

    installer_path = Path(sys.argv[1])
    install_dir_text = sys.argv[2] if len(sys.argv) >= 3 and sys.argv[2] not in ("", ".") else DEFAULT_INSTALL_DIR
    install_dir = Path(install_dir_text)

    if not installer_path.is_file():
        output_json({"success": False, "error": f"安装器不存在：{installer_path}"}, 1)

    try:
        log(f"Bitvise 安装器：{installer_path}")
        log(f"目标安装目录：{install_dir}")
        prepare_install_dir(install_dir)
        warning_note = run_installer(installer_path, install_dir)

        main_exe = install_dir / "BvSsh.exe"
        if not main_exe.is_file():
            raise RuntimeError(f"安装完成但未找到主程序：{main_exe}")

        if warning_note:
            log(warning_note)
            if note_path:
                note_path.write_text(warning_note, encoding="utf-8")
        output_json({"success": True, "message": f"Bitvise SSH Client 已安装到 {install_dir}",
                     "warning": warning_note})
    except Exception as exc:
        log(f"ERROR: {exc}")
        output_json({"success": False, "error": str(exc), "log": str(LOG_PATH)}, 1)


if __name__ == "__main__":
    main()
