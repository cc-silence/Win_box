"""进程启动的一次性缓存维护，不保存或标准化用户配置。"""

import os
import tempfile
from pathlib import Path


def cleanup_startup_caches(cancel, warn, update_root):
    """仅维护 WinBox 自有更新缓存；不再访问独立工具及遗留字典工作区。"""
    from modules.update_services.update_workspace import cleanup_stale_update_workspaces
    cleanup_stale_update_workspaces(update_root, cancel, warn=warn)
    if cancel():return
    from modules.config_manager import BASE_DIR
    from modules.app_update_services.cache import prune_completed
    from modules.app_update_services.retirement import cleanup_retired
    cleanup_retired(BASE_DIR,cancel=cancel)
    prune_completed(BASE_DIR,cancel=cancel)


def startup_cache_roots():
    """返回固定自有根路径，无 mkdir 或配置写入副作用。"""
    return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WinBox" / "update-work"
