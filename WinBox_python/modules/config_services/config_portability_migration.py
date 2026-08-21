"""跨机器复制配置后的随包路径迁移。

主要作用：用户直接用另一台电脑的 config 目录覆盖本机配置时，在创建页面前统一
加载各业务配置管理器。管理器会把 images、user_scripts、bin 等随 WinBox 移动的
旧绝对路径改写为 {APP_DIR}，外部安装目录和常用文件目标则保持原值。
"""

from modules.config_manager import DownloadConfigManager
from modules.config_services.command_items_manager import CommandItemsManager
from modules.config_services.quick_settings_manager import QuickSettingsManager
from modules.config_services.shortcut_files_manager import ShortcutFilesManager
from modules.config_services.software_items_manager import SoftwareItemsConfigManager


def migrate_portable_config_paths():
    """加载所有含随包资源引用的配置，触发各自的路径迁移并自动回写。

    返回值：无。
    副作用：仅在发现另一台电脑遗留的包内绝对路径时重写对应配置文件。不会修改
    用户软件安装目录、外部文件目标或自定义的其他磁盘下载目录。
    """

    for manager in (
        SoftwareItemsConfigManager(),
        QuickSettingsManager(),
        CommandItemsManager(),
        ShortcutFilesManager(),
        DownloadConfigManager(),
    ):
        manager.load()
