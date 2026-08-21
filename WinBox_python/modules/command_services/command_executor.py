"""常用命令的运行期执行器。"""

import ctypes
import shlex
import subprocess
from pathlib import Path

from modules.config_manager import resolve_portable_path
from modules.config_services.command_items_manager import CommandItem


class CommandExecutor:
    """按配置的六种模式启动常用命令，不创建 UI。

    输入参数：item 是已保存的 CommandItem。
    返回值：(success, message)，失败原因由调用界面显示。
    副作用：启动系统入口、CMD、PowerShell、BAT、HTA 或 EXE；管理员模式触发 Windows UAC。
    调用限制：调用方必须在主线程展示错误提示；执行器不读写命令配置。
    """

    @staticmethod
    def run(item: CommandItem, admin_override=None):
        """根据命令模式依次启动主、备用目标，并在每次执行前校验资源。

        参数：item 是已保存的命令；admin_override 为 True 时仅本次强制走 UAC，None 时
        使用条目自身的管理员设置。
        返回值：(success, message)。只有主、备用命令都无法启动时才返回失败信息。
        副作用：会启动外部程序或 Windows 设置；不会修改条目和 JSON 配置。
        """
        command_texts = [item.command_text]
        fallback = str(getattr(item, "fallback_command_text", "") or "").strip()
        if fallback and fallback != item.command_text:
            command_texts.append(fallback)
        run_as_admin = item.admin_required if admin_override is None else bool(admin_override)
        errors = []
        for index, command_text in enumerate(command_texts):
            success, message = CommandExecutor._run_once(item, command_text, run_as_admin)
            if success:
                return True, ""
            label = "主命令" if index == 0 else "备用命令"
            errors.append(f"{label} {command_text}：{message}")
        return False, f"无法启动快捷命令：{item.name}\n" + "\n".join(errors)

    @staticmethod
    def _run_once(item, command_text, run_as_admin):
        """尝试启动单个命令文本，供主命令和备用命令共用同一启动规则。"""
        try:
            executable, arguments, working_dir = CommandExecutor._command_parts(item, command_text)
            if run_as_admin:
                result = ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, arguments, str(working_dir), 1)
                if result <= 32:
                    return False, "Windows 拒绝管理员启动。请确认已授予 UAC 权限。"
                return True, ""
            if item.command_mode == "shell_open":
                result = ctypes.windll.shell32.ShellExecuteW(None, "open", executable, arguments, str(working_dir), 1)
                if result <= 32:
                    return False, "Windows 无法识别或打开该系统入口。"
                return True, ""
            subprocess.Popen(
                CommandExecutor._popen_command(item, command_text),
                cwd=str(working_dir),
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            return True, ""
        except (OSError, ValueError) as error:
            return False, str(error)

    @staticmethod
    def _command_parts(item, command_text):
        """返回 Windows 启动需要的可执行文件、参数字符串和工作目录。"""
        mode = item.command_mode
        if mode in {"bat", "hta", "exe"}:
            target = resolve_portable_path(command_text)
            if not target.is_file():
                raise ValueError(f"命令目标文件不存在：{target}。请重新编辑该命令。")
            working_dir = item.resolve_working_dir() if item.working_dir else target.parent
            if not working_dir.is_dir():
                raise ValueError(f"工作目录不存在：{working_dir}。请重新选择有效目录。")
            extra = CommandExecutor._split_arguments(item.arguments)
            if mode == "bat":
                return "cmd.exe", subprocess.list2cmdline(["/d", "/c", str(target), *extra]), working_dir
            if mode == "hta":
                return "mshta.exe", subprocess.list2cmdline([str(target), *extra]), working_dir
            return str(target), subprocess.list2cmdline(extra), working_dir
        if mode == "cmd":
            return "cmd.exe", "/d /c " + command_text, Path.cwd()
        if mode == "powershell":
            return "powershell.exe", "-NoProfile -Command " + command_text, Path.cwd()
        if mode == "shell_open":
            arguments = CommandExecutor._split_arguments(item.arguments)
            # CPL 是 System32 中由控制面板加载的模块，不是当前工作目录下可直接打开的文件。
            if command_text.lower().endswith(".cpl"):
                return "control.exe", subprocess.list2cmdline([command_text, *arguments]), Path.cwd()
            return command_text, subprocess.list2cmdline(arguments), Path.cwd()
        raise ValueError(f"不支持的命令执行方式：{mode}")

    @staticmethod
    def _popen_command(item, command_text):
        """返回非管理员模式的参数数组，避免 CMD/PowerShell 参数被错误整体引用。"""
        mode = item.command_mode
        if mode == "shell_open":
            executable, arguments, _working_dir = CommandExecutor._command_parts(item, command_text)
            return [executable, *CommandExecutor._split_arguments(arguments)]
        if mode == "cmd":
            return ["cmd.exe", "/d", "/c", command_text]
        if mode == "powershell":
            return ["powershell.exe", "-NoProfile", "-Command", command_text]
        target = resolve_portable_path(command_text)
        extra = CommandExecutor._split_arguments(item.arguments)
        if mode == "bat":
            return ["cmd.exe", "/d", "/c", str(target), *extra]
        if mode == "hta":
            return ["mshta.exe", str(target), *extra]
        if mode == "exe":
            return [str(target), *extra]
        raise ValueError(f"不支持的命令执行方式：{mode}")

    @staticmethod
    def _split_arguments(text):
        """拆分文件模式的附加参数，保留 Windows 常见引号分组。"""
        value = str(text or "").strip()
        return shlex.split(value, posix=False) if value else []
