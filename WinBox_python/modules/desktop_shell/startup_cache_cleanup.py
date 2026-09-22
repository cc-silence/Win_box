"""进程启动的一次性缓存维护，不保存或标准化用户配置。"""

import json
import os
import tempfile
from pathlib import Path


def cleanup_startup_caches(cancel, warn, settings_path, crack_root, update_root):
    """后台先清更新工作区，再按只读配置中的全部路径保护旧字典来源。

    保护名单来自旧单文件（存在时兼容读取）和拆分后的实时抓包跑包配置；
    拆分模式下旧单文件不存在，只读旧文件会使名单为空，导致仍在使用的
    字典缓存被误删。
    """
    from modules.update_services.update_workspace import cleanup_stale_update_workspaces
    from modules.crack_services.cache_cleanup import cleanup_dictionary_cache
    from modules.config_services.capture_settings_manager import CaptureSettingsManager
    cleanup_stale_update_workspaces(update_root, cancel, warn=warn)
    path = Path(settings_path)
    references = []
    documents = []
    if path.exists():
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("配置过大，保留旧字典缓存，请检查配置文件")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("配置格式无法确认，保留旧字典缓存")
        documents.append(data)
    documents.append(CaptureSettingsManager().load())
    pending = documents
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str) and (Path(item).is_absolute() or item.startswith("{")):
            references.append(CaptureSettingsManager.resolve_path(item))
    cleanup_dictionary_cache(Path(crack_root) / "dictionary-cache", references, cancel, warn)
    try:
        legacy = Path.home() / "AppData" / "Local" / "WinBox" / "crack-work" / "dictionary-cache"
        if legacy.resolve(strict=False) != Path(crack_root, "dictionary-cache").resolve(strict=False):
            cleanup_dictionary_cache(legacy, references, cancel, warn)
    except (OSError, ValueError) as exc:
        warn(f"旧版本字典缓存保留：{exc}。", "warning")


def startup_cache_roots():
    """返回固定自有根路径，无 mkdir 或配置写入副作用。"""
    from modules.config_manager import CRACK_WORK_DIR
    return (CRACK_WORK_DIR,
            Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WinBox" / "update-work")
