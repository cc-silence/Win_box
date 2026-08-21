import ctypes
import shlex
import subprocess
from pathlib import Path

from modules.config_services.quick_settings_manager import QuickSettingsItem
from modules.platform_services.windows_user_paths import current_user_desktop


class QuickSettingsExecutor:
    """执行常用设置项目，不创建 UI、不读写配置文件。

    输入参数：item 是已经通过配置校验的 QuickSettingsItem。
    返回值：(success, message)，message 用于页面显示失败原因。
    副作用：启动 BAT、PowerShell、HTA 或 EXE 进程；管理员模式会触发 Windows UAC。
    调用限制：调用方负责在主线程显示错误提示；这里不创建 QMessageBox/QDialog。
    """

    @staticmethod
    def run(item: QuickSettingsItem):
        target = item.resolve_target_path()
        if not target.exists() or not target.is_file():
            return False, f"目标文件不存在：{target}。请重新编辑该快捷设置并选择有效文件。"

        working_dir = item.resolve_working_dir() if item.working_dir else target.parent
        if not working_dir.exists() or not working_dir.is_dir():
            return False, f"工作目录不存在：{working_dir}。请清空工作目录或重新选择有效目录。"

        try:
            arguments = QuickSettingsExecutor._split_arguments(item.arguments)
            if item.pass_caller_desktop:
                desktop = current_user_desktop()
                if not desktop.is_dir():
                    return False, f"当前用户桌面目录不可用：{desktop}。请检查 Windows 用户目录设置后重试。"
                # 必须在 ShellExecuteW 提权前传递，提权后 HKCU 可能切换到管理员账户。
                arguments.extend(("--desktop", str(desktop)))
            executable, params = QuickSettingsExecutor._admin_command_parts(item, target, arguments)
            if item.admin_required:
                result = ctypes.windll.shell32.ShellExecuteW(
                    None, "runas", executable, params, str(working_dir), 1
                )
                if result <= 32:
                    return False, f"Windows 拒绝启动目标文件：{target}。请检查管理员权限或取消管理员运行。"
                return True, ""

            subprocess.Popen(
                QuickSettingsExecutor._command(item, target, arguments),
                cwd=str(working_dir),
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            return True, ""
        except (OSError, ValueError) as error:
            return False, f"启动失败：{target}\n原因：{error}"

    @staticmethod
    def _split_arguments(arguments):
        """把用户输入的命令行参数拆成参数数组，保留常见引号分组。"""
        text = str(arguments or "").strip()
        return shlex.split(text, posix=False) if text else []

    @staticmethod
    def _command(item, target: Path, arguments):
        """返回普通启动使用的完整命令数组。"""
        if item.target_type == "bat":
            return ["cmd.exe", "/c", str(target), *arguments]
        if item.target_type == "ps1":
            return [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(target), *arguments,
            ]
        if item.target_type == "hta":
            return ["mshta.exe", str(target), *arguments]
        return [str(target), *arguments]

    @staticmethod
    def _admin_command_parts(item, target: Path, arguments):
        """返回管理员启动所需的可执行文件和参数字符串。"""
        if item.target_type == "bat":
            return "cmd.exe", "/c " + subprocess.list2cmdline([str(target), *arguments])
        if item.target_type == "ps1":
            params = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(target), *arguments]
            return "powershell.exe", subprocess.list2cmdline(params)
        if item.target_type == "hta":
            return "mshta.exe", subprocess.list2cmdline([str(target), *arguments])
        return str(target), subprocess.list2cmdline(arguments)
