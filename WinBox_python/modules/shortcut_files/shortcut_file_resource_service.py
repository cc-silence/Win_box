"""常用文件的路径和显示图标校验服务。"""

from pathlib import Path

from modules.config_manager import IMAGES_DIR, make_portable_path, resolve_portable_path


class ShortcutFileResourceService:
    """校验常用文件的外部目标与可选显示图标。

    常用文件允许指向任意可访问的本地文件或文件夹，因此不能套用命令脚本的目录限制。
    服务只验证资源，不复制、移动、改名或修改用户文件。
    """

    IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".ico", ".svg"}

    @staticmethod
    def prepare_target_path(value, target_type=None):
        """校验目标存在且类型正确，返回可移植路径。"""
        path = resolve_portable_path(value)
        if not path.exists():
            raise ValueError(f"目标不存在：{path}。请重新选择文件或文件夹。")
        actual_type = "folder" if path.is_dir() else "file" if path.is_file() else ""
        if not actual_type:
            raise ValueError(f"目标不是可打开的文件或文件夹：{path}。")
        if target_type and target_type != actual_type:
            raise ValueError("选择的目标类型与实际资源不一致。")
        return make_portable_path(path), actual_type

    @classmethod
    def prepare_icon_path(cls, value):
        """校验可选图片图标；图标必须位于 images 目录，便于预设安全携带。"""
        text = str(value or "").strip()
        if not text:
            return ""
        path = resolve_portable_path(text)
        if not path.is_file():
            raise ValueError(f"显示图标不存在：{path}。")
        if path.suffix.lower() not in cls.IMAGE_SUFFIXES:
            raise ValueError("显示图标必须是 PNG、JPG、ICO 或 SVG 图片。")
        try:
            path.resolve().relative_to(IMAGES_DIR.resolve())
        except ValueError as error:
            raise ValueError(f"显示图标必须位于图片目录：{IMAGES_DIR}。") from error
        return make_portable_path(path)

    @staticmethod
    def suggested_name(path):
        """根据文件或文件夹生成初始显示名，不修改原始名称。"""
        target = Path(path)
        return target.stem if target.is_file() and target.suffix else target.name
