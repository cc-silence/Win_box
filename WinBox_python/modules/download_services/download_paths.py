"""WinBox 下载目录路径规则。

主要作用：统一软件显示名称到 Windows 下载子目录的映射，供下载、扫描和更新入口共用。
输入参数：name 是软件显示名称；download_manager 是下载目录配置管理器。
返回值：安全目录名或软件专属下载目录 Path。
副作用：只计算路径，不创建目录、不读取界面状态。
调用限制：创建目录的调用方需自行处理 OSError；不能用原始软件名称直接拼接路径。
"""

import re
from pathlib import Path, PureWindowsPath

from modules.config_manager import resolve_portable_path


INVALID_WINDOWS_NAME_CHARS = r'<>:"/\\|?*'


def safe_software_dir_name(name):
    """将软件显示名称转换成 Windows 可用目录名。

    参数：name 是软件配置中的显示名称。
    返回值：``(safe_name, renamed)``，后者表示是否替换了非法或末尾无效字符。
    副作用：无，不访问文件系统。
    """
    original = str(name or "").strip()
    cleaned = re.sub(f"[{re.escape(INVALID_WINDOWS_NAME_CHARS)}]+", "_", original)
    cleaned = cleaned.strip(" ._")
    return cleaned or "未命名软件", cleaned != original


def validate_download_location(location):
    """检查自定义目录，避免子目录越界或相对路径被误用。"""
    if not isinstance(location, dict) or not location.get("enabled"):
        return ""
    mode = location.get("mode")
    text = str(location.get("path", "") or "").strip()
    if not text:
        return "请填写自定义下载位置。"
    if mode == "subdir":
        path = PureWindowsPath(text)
        if not path.parts or path.is_absolute() or path.drive or path.root or any(part in {".", ".."} for part in path.parts):
            return "子目录必须是全局下载目录内的相对路径，例如 tools\\browser。"
        if any(any(ch in part for ch in '<>:"|?*') or part.endswith((' ', '.')) for part in path.parts):
            return "子目录名包含 Windows 不支持的字符。"
        return ""
    if mode == "absolute":
        path = resolve_portable_path(text)
        if not path.is_absolute():
            return "完全自定义模式需填写完整目录路径。"
        if path.exists() and not path.is_dir():
            return "下载位置是文件，请选择一个目录。"
        return ""
    return "下载位置模式无效，请重新选择。"


def software_download_directory(download_manager, name, configured_download_dir="", node=None, download_root=None):
    """返回软件实际下载目录，供下载和扫描共享。"""
    location = (node or {}).get("download_location", {})
    error = validate_download_location(location)
    if error:
        raise ValueError(error)
    if isinstance(location, dict) and location.get("enabled") and location.get("mode") == "absolute":
        return resolve_portable_path(str(location["path"]).strip())
    if download_root is not None:
        root = Path(download_root)
    else:
        configured = str(configured_download_dir or "").strip()
        if not configured:
            config = download_manager.load(migrate=False)
            configured = config.get("download", "download_dir", fallback="")
        root = Path(download_manager.normalized_download_dir(configured))
    if isinstance(location, dict) and location.get("enabled"):
        target = root.joinpath(*PureWindowsPath(str(location["path"]).strip()).parts)
        try:
            target.resolve().relative_to(root.resolve())
        except ValueError as exc:
            raise ValueError("子目录不能指向全局下载目录之外。") from exc
        return target
    safe_name, _renamed = safe_software_dir_name(name)
    return root / safe_name
