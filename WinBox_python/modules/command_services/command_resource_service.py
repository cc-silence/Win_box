"""常用命令条目的资源和命令内容校验。"""

from pathlib import Path

from modules.config_manager import BASE_DIR, IMAGES_DIR, make_portable_path, resolve_portable_path


COMMAND_SCRIPT_DIR = BASE_DIR / "user_scripts" / "command"
FILE_COMMAND_MODES = {"bat", "hta", "exe"}


class CommandResourceService:
    """校验命令条目的图标、文件目标、命令文本和工作目录。"""

    @staticmethod
    def ensure_command_script_dir():
        """确保用户自定义命令脚本目录存在并返回该目录。"""
        COMMAND_SCRIPT_DIR.mkdir(parents=True, exist_ok=True)
        return COMMAND_SCRIPT_DIR

    @staticmethod
    def prepare_icon_path(value):
        """校验图标位于 images 目录，并返回可移植路径。"""
        return CommandResourceService._prepare_file(
            value, IMAGES_DIR, "图标文件", {".png", ".jpg", ".jpeg", ".ico", ".svg"}, False
        )

    @staticmethod
    def prepare_command_text(value, command_mode):
        """校验并标准化命令文本或文件目标。

        shell_open 只接受单行系统入口；CMD/PowerShell 可保留多行指令；文件方式会验证
        资源位置和扩展名，避免把任意外部文件写入命令预设。
        """
        text = str(value or "").strip()
        if not text:
            raise ValueError("命令内容不能为空。")
        if command_mode in {"shell_open", "cmd", "powershell"}:
            if "\x00" in text:
                raise ValueError("命令内容不能包含空字符。")
            if command_mode == "shell_open" and ("\r" in text or "\n" in text):
                raise ValueError("Windows 系统入口只能填写一行命令。")
            return text
        if command_mode == "bat":
            return CommandResourceService._prepare_file(text, COMMAND_SCRIPT_DIR, "BAT 脚本", {".bat"}, True)
        if command_mode == "hta":
            return CommandResourceService._prepare_file(text, COMMAND_SCRIPT_DIR, "HTA 脚本", {".hta"}, True)
        if command_mode == "exe":
            return CommandResourceService._prepare_file(text, BASE_DIR, "EXE 文件", {".exe"}, True)
        raise ValueError("请选择有效的命令执行方式。")

    @staticmethod
    def prepare_optional_command_text(value, command_mode):
        """校验可选备用命令，空内容表示此条目不提供备用启动方式。

        参数：value 是备用命令输入内容；command_mode 必须与主命令的执行方式一致。
        返回值：空字符串或已按主命令规则标准化的备用命令。
        副作用：文件方式会检查备用目标是否存在，但不会复制、移动或修改该文件。
        """
        text = str(value or "").strip()
        return CommandResourceService.prepare_command_text(text, command_mode) if text else ""

    @staticmethod
    def prepare_working_dir(value):
        """校验可选工作目录并返回可移植路径。"""
        text = str(value or "").strip()
        if not text:
            return ""
        path = resolve_portable_path(text)
        if not path.is_dir():
            raise ValueError(f"工作目录不存在：{path}。")
        return make_portable_path(path)

    @staticmethod
    def _prepare_file(value, root: Path, label, suffixes, required):
        text = str(value or "").strip()
        if not text:
            if required:
                raise ValueError(f"{label}不能为空。")
            return ""
        path = resolve_portable_path(text)
        if not path.is_file():
            raise ValueError(f"{label}不存在：{path}。")
        if path.suffix.lower() not in suffixes:
            raise ValueError(f"{label}必须是以下类型：{'、'.join(sorted(suffixes))}。")
        try:
            path.resolve().relative_to(root.resolve())
        except ValueError as error:
            raise ValueError(f"{label}必须放在 {root} 目录内。") from error
        return make_portable_path(path)
