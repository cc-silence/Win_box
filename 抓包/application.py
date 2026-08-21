"""抓包工具的应用对象和配置管理器。

作用：补齐抓包模块原有代码依赖的 Application 单例接口，并初始化网络抓包配置。
输入：Application 接收 QApplication 的命令行参数；配置路径固定为本目录下的 config。
副作用：首次运行时可能创建 config/network_manager.json 和 config/global.json。
"""

import os
import sys

from PySide6.QtWidgets import QApplication

from modules.configs.configs import ConfigModel, FakeConfig
from modules.configs.network_manager import NetworkManagerConfig


class GlobalConfig(FakeConfig):
    """提供全局配置默认数据，避免旧 FakeConfig 缺少类级 `_data`。"""

    _data = {}


class ConfigManager:
    """管理抓包工具使用的配置对象。

    作用：提供 get_config(name) 和 manager[name] 两种访问方式，兼容现有抓包模块。
    输入：app_dir 为程序目录，config_dir 为用户配置目录。
    返回：get_config 返回对应的配置对象。
    副作用：初始化时加载已有 JSON 配置，配置修改后由各配置对象自行保存。
    """

    def __init__(self, app_dir, config_dir):
        version = (2, 3, 5, "", -1, 0)
        model = ConfigModel(app_dir, config_dir, version)

        self._configs = {
            "network_manager": NetworkManagerConfig(model),
            "global": GlobalConfig(
                "global",
                model,
                {
                    "proxy": {"ip": "127.0.0.1", "port": 1081},
                    "system": {},
                    "password": "",
                    "save_password": False,
                },
            ),
        }

        for config in self._configs.values():
            config.load_config()

    def get_config(self, name):
        """按名称返回配置；未知名称直接抛出 KeyError，避免静默使用错误配置。"""
        return self._configs[name]

    def __getitem__(self, name):
        """支持 config_manager['global'] 形式的旧代码访问。"""
        return self.get_config(name)


class Application(QApplication):
    """抓包工具的 QApplication 子类。

    作用：创建 Qt 应用并挂载 config_manager，供 mlib.get_app() 获取。
    输入：argv 为 QApplication 的命令行参数。
    返回：Application 单例由 QApplication.instance() 提供。
    副作用：初始化抓包配置目录和配置对象。
    """

    def __init__(self, argv=None):
        super().__init__(argv if argv is not None else sys.argv)
        app_dir = os.path.dirname(os.path.abspath(__file__))
        config_dir = os.path.join(app_dir, "config")
        self.config_manager = ConfigManager(app_dir, config_dir)
