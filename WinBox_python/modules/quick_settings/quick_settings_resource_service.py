from modules.config_manager import (
    BASE_DIR,
    IMAGES_DIR,
    USER_SCRIPTS_DIR,
    make_portable_path,
    resolve_portable_path,
)


DEFAULT_QUICK_SETTINGS_ICON_PATH = (
    BASE_DIR / "images" / "user_icons" / "icons_quick_settings" / "Command Palette.png"
)


class QuickSettingsResourceService:
    """校验常用设置依赖资源并转换为可移植路径。

    输入参数：图标、目标文件和工作目录的用户输入路径。
    返回值：通过校验后的 `{APP_DIR}` 路径字符串。
    副作用：只读取文件系统，不创建、复制或修改用户资源。
    调用限制：图标必须位于 images；BAT/PowerShell/HTA 必须位于 user_scripts；EXE 必须位于应用目录。
    """

    @staticmethod
    def prepare_icon_path(value):
        return QuickSettingsResourceService._prepare_file(
            value, IMAGES_DIR, "图标文件", {".png", ".jpg", ".jpeg", ".ico", ".svg"}, False
        )

    @staticmethod
    def prepare_target_path(value, target_type):
        root = USER_SCRIPTS_DIR if target_type in {"bat", "ps1", "hta"} else BASE_DIR
        suffixes = {".bat", ".ps1", ".hta"} if target_type in {"bat", "ps1", "hta"} else {".exe"}
        return QuickSettingsResourceService._prepare_file(value, root, "目标文件", suffixes, True)

    @staticmethod
    def prepare_working_dir(value):
        text = str(value or "").strip()
        if not text:
            return ""
        path = resolve_portable_path(text)
        if not path.exists() or not path.is_dir():
            raise ValueError(f"工作目录不存在：{path}。请重新选择有效目录。")
        return make_portable_path(path)

    @staticmethod
    def _prepare_file(value, root, label, suffixes, required):
        text = str(value or "").strip()
        if not text:
            if required:
                raise ValueError(f"{label}不能为空。")
            return ""
        path = resolve_portable_path(text)
        if not path.exists() or not path.is_file():
            raise ValueError(f"{label}不存在，请重新选择文件。")
        if path.suffix.lower() not in suffixes:
            raise ValueError(f"{label}必须是以下类型：{'、'.join(sorted(suffixes))}。")
        try:
            path.resolve().relative_to(root.resolve())
        except ValueError as error:
            raise ValueError(f"{label}必须放在 {root} 目录内。") from error
        return make_portable_path(path)
