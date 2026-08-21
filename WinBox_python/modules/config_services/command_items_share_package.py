"""常用命令预设服务，复用启动器预设归档流程。"""

from modules.config_services.quick_settings_share_package import QuickSettingsSharePackageManager


class CommandItemsSharePackageManager(QuickSettingsSharePackageManager):
    """使用独立包类型和资源规则导入导出常用命令列表。"""

    LIST_TYPE = "winboxcommandlist"
    ITEM_TYPE = "winboxcommanditem"
    LIST_SUFFIX = ".winboxcommandlist"
    ITEM_SUFFIX = ".winboxcommanditem"
    LIST_LABEL = "常用命令列表"
    ITEM_LABEL = "常用命令预设"

    def _resource_values(self, item):
        """系统入口、CMD、PowerShell 无文件资源；文件模式才打包目标文件。"""
        values = [item.get("icon_path")]
        if item.get("command_mode") in {"bat", "hta", "exe"}:
            values.append(item.get("command_text"))
            values.append(item.get("fallback_command_text"))
        return values
