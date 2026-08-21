"""设置窗口编辑会话状态。

管理一次打开设置期间的配置快照、外部文件变更标识和外观恢复基线。保存校验、页面控件
读写和导入资源事务仍由 SettingsWindow 编排，避免会话层依赖具体设置页面。
"""

import copy

from modules.ui_scale_manager import UiScaleManager


class SettingsEditSession:
    """保存 SettingsWindow 当前编辑会话的纯内存状态。"""

    def __init__(self, window):
        """记录设置窗口，不读取文件或修改控件。"""

        self._window = window

    def capture_snapshot(self):
        """返回当前各配置域和软件树的深拷贝快照，供确定和取消比较。"""

        window = self._window
        return {
            "config": copy.deepcopy(window.config),
            "download_config": copy.deepcopy(window.download_config),
            "software_items_config": copy.deepcopy(window.software_items_config),
            "update_settings_config": copy.deepcopy(window.update_settings_config),
            "software_items": copy.deepcopy(
                window.software_tree.export_items()
                if hasattr(window, "software_tree")
                else window.software_items_config.get("items", [])
            ),
            "quick_settings_config": copy.deepcopy(window._quick_settings_manager.load()),
            "command_items_config": copy.deepcopy(window._command_items_manager.load()),
            "shortcut_files_config": copy.deepcopy(window._shortcut_files_manager.load()),
        }

    def source_signature(self):
        """返回设置相关配置文件的轻量签名，供再次打开时判断是否必须重载。"""

        window = self._window
        managers = (
            window.config_manager, window.download_config_manager, window.software_items_manager,
            window.update_settings_manager, window._quick_settings_manager,
            window._command_items_manager, window._shortcut_files_manager,
        )
        signature = []
        for manager in managers:
            path = getattr(manager, "path", None)
            if path is None:
                continue
            try:
                stat = path.stat()
                signature.append((str(path), stat.st_mtime_ns, stat.st_size))
            except OSError:
                signature.append((str(path), None, None))
        return tuple(signature)

    def refresh_appearance_baseline(self):
        """返回当前配置对应的主题、缩放、树缩放和字体恢复基线。"""

        window = self._window
        return {
            "theme": window.config.get("ui", "theme", fallback=window.config_manager.DEFAULT_THEME_LABEL),
            "ui_scale": UiScaleManager.clamp_global_scale(window.config.get("ui", "scale", fallback="96")),
            "tree_scale": window.software_items_manager.clamp_ui_scale(window.software_items_config.get("ui_scale", 100)),
            "font": window.config.get("ui", "font", fallback="default"),
            "font_size": UiScaleManager.clamp_font_size(window.config.get("ui", "font_size", fallback="10")),
        }
