__all__ = [
    'Config',
    'ConfigModel'
]

import copy
import enum
import os
import threading
import typing

from PySide6.QtCore import QObject, Signal

from mlib import get_app
from mlib.loginfo import capture_error_log, get_logger_safe
from mlib.undo_queues import UndoQueueManager
from mlib.json_utils import load_json, save_json

LOG = get_logger_safe("configs")


class VersionOperate(enum.IntEnum):
    """
   _data = {  # 自定义配置字典
        'test': {
            'test': 'test'
        }
        'test1': 'test1'
    }

    _version_table = {  # 版本映射表，假设当前版本时1.1版本，旧版本1.0版本的配置映射到当前版本的属性对应表
        (0, 0, 1): [
            {'test': 'test.test'},  # 原先旧版本的test现在对应test.test属性},
            function(ConfigObject, config_dict)  # 使用函数处理
        ],
        (0, 0, 2): {'test': 'test.test'},  # 原先旧版本的test现在对应test.test属性
        (0, 0, 3): function(ConfigObject, config_dict)  # 使用函数处理
        (0, 0, 4): [
            function(ConfigObject, config_dict)  # 使用函数处理,
            {}, 函数处理一部分特殊配置部分，剩下没有变化的部分提示软件调用默认策略处理
        ]
    }

    _version_table = {  # 版本映射表，假设当前版本时1.1版本，旧版本1.0版本的配置映射到当前版本的属性对应表
        (0, 0, 1): {
            'test': [
                {'op': NewKey, value:"test.test"},
                RemoveKey,
            ]
        },
    }



    """
    Remove = enum.auto()  # 删除这个配置属性
    SetValue = enum.auto()  # 不接受配置文件的值，而是使用我们指定的值
    NewKey = enum.auto()  # 新的Key值
    Function = enum.auto()  # 使用函数处理


class QAbstractConfigModel(QObject):
    saved = Signal(str, bool)  # 保存完成后发送的信号
    loaded = Signal(str, bool)  # 加载完成后发送的喜好
    value_changed = Signal(str, object)  # 属性值发生变化

    def __init__(self, parent=None):
        super(QAbstractConfigModel, self).__init__(parent)
        self.undo_manager = UndoQueueManager()


class ConfigModel(QAbstractConfigModel):
    def __init__(self, app_dir, config_dir, version, parent=None):
        super(ConfigModel, self).__init__(parent)
        self.undo_manager = UndoQueueManager()
        self.__app_dir = app_dir
        self.__config_dir = config_dir
        self.__app_version = version

    @property
    def configs_dir(self):
        return self.__config_dir

    @property
    def version_tuple(self):
        return self.__app_version

    def get_dir(self, dir_name=''):
        """
        获取当前程序目录
        :param dir_name:
        :return:
        """
        return os.path.join(self.__app_dir, dir_name)


class Config:
    """基础配置文件类"""
    # name 为配置名称 用于唯一标识配置，
    # 同时也是配置保存文件的名称 所以不允许存在空格或文件名不能使用的特殊字符
    name = 'config'
    _version_table = {}  # 旧版本的兼容表
    _data: dict  # 实际配置数据
    _instance = None

    class _ConfigObject(QObject):
        value_changed = Signal(str, object, name='valueChanged')

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super(Config, cls).__new__(cls)
        else:
            raise RuntimeError('{}类只允许实例化一次'.format(cls.__name__))
        return cls._instance

    def __init__(self, model: ConfigModel):
        self._data = copy.deepcopy(self._data)
        self.model = model
        self._object = self._ConfigObject()
        self.value_changed = self._object.value_changed

    def __getitem__(self, item) -> typing.Any:
        return self._data[item]

    def __setitem__(self, key, value):
        """
        设置配置文件并且不受undo控制
        :param key: 配置名
        :param value: 要设置的值
        :return:
        """
        self._data[key] = value

    @property
    def config_path(self):
        """
        返回配置文件路径
        :return:
        """
        return os.path.join(self.model.configs_dir, '{}{}'.format(self.name, '.json'))

    @property
    def version_tuple(self):
        """
        返回应用程序版本数组
        :return:
        """
        return self.model.version_tuple

    @classmethod
    def instance(cls):
        """
        返回配置实例
        :return:
        """
        return cls._instance

    def to_dict(self) -> dict:
        """
        返回配置字典的副本
        :return: dict
        """
        return copy.deepcopy(self._data)

    def from_dict(self, config: dict, version_table=None):
        """
        从配置字典更新当前储存的配置
        :param config: 符合配置结构的字典
        :param version_table: 版本映射表
        :return:
        """
        if version_table and (isinstance(version_table, dict or callable(version_table))):
            version_table = [version_table]

        if version_table and isinstance(version_table, (list, tuple)):
            for strategy in version_table:
                if strategy and isinstance(strategy, dict):
                    self._version_from_dict(self._data, config, version_table=strategy)
                elif isinstance(strategy, dict):
                    self._from_dict(self._data, config)
                elif strategy and callable(strategy):
                    strategy(self, config)
        elif version_table:
            raise TypeError("config {} VersionTable Need dict or function not {} type".format(
                self.name, type(version_table))
            )
        else:
            self._from_dict(self._data, config)

    def load_config(self, send_finished=True):
        """
        加载配置文件
        :return: 配置文件是否存在
        """
        exist_config = False
        config_filepath = self.config_path
        # 如果目录不存在则创建
        configs_dir = os.path.dirname(config_filepath)
        if not os.path.isdir(configs_dir):
            os.makedirs(configs_dir, exist_ok=True)

        if os.path.isfile(config_filepath):
            config_json = load_json(config_filepath)

            # 获取配置文件版本
            if self._test_version(config_json):
                # name = config_json['version']
                version = config_json['version']
                config = config_json['config']
            else:
                # name = self.name
                version = (1, 2, 0)
                config = config_json
            self.compatibility(config_json, version)
            version_table = None

            # 检测版本映射表，适配旧版本配置文件
            if version and tuple(version[:3]) != self.version_tuple[:3]:
                version_table = self._version_table.get(tuple(version[:3]))
            with capture_error_log(LOG):
                self.from_dict(config, version_table)
            exist_config = True
        if send_finished:
            self.model.loaded.emit(self.name, exist_config)  # 加载完成发送
        return exist_config

    def save_config(self, send_finished=True):
        """
        写出配置文件
        :return:
        """
        config_filepath = self.config_path

        # 如果目录不存在则创建
        configs_dir = os.path.dirname(config_filepath)
        if not os.path.isdir(configs_dir):
            os.makedirs(configs_dir, exist_ok=True)

        write_table = dict(
            name=self.name,
            version=self.version_tuple,
            config=self.to_dict(),
        )

        save_json(config_filepath, write_table, indent=2)
        if send_finished:
            self.model.saved.emit(self.name, True)  # 加载完成发送

    def get_prop(self, key, unfold=True, default=None):
        """
        获取属性
        get_prop("prop.other")

        :param key: 属性的名称
                   属性名.其他->prop.other
        :param default:
        :return: 对应属性的数据
        """
        if unfold:
            data, name = self._parser_prop(self._data, key)
        else:
            data, name = self._data, key
        return data[name] if data else default

    def set_prop(self, key, value, unfold=True):
        """
        设置属性
        set_prop("prop.other", data)
        :param key: 属性的名称
                    属性名.其他->prop.other
        :param value: 需要填充的数据
        :return:
        """
        undo_queue = self.model.undo_manager.request(self.name)
        if unfold:
            data, name = self._parser_prop(self._data, key, True)
        else:
            data, name = self._data, key
        undo_queue.push(data, name, value)
        self.value_changed.emit(key, value)
        self.model.value_changed.emit(key, value)

    def get_dir(self, dir_name=''):
        """
        获取当前程序目录
        :param dir_name:
        :return:
        """
        return self.model.get_dir(dir_name)

    def join_path(self, *args):
        """
        合并路径,直接调用os.path.join
        :param args:
        :return:
        """
        return os.path.join(*args)

    def _parser_prop(self, data, key, create_key=False):
        name = key
        # if key.startswith('${') and key.endswith('}'):
        #     name = key[2:-1]
        splits = name.split('.')
        for name_ in splits[:-1]:
            if data is not None and name is not None:
                if name_ in data:
                    data = data[name_]
                elif create_key:
                    data[name_] = data = {}  # 启用创建，data始终不为空
                else:
                    data = None  # 设置数据
        name = splits[-1]

        return data, name

    def _from_dict(self, data, config: dict):
        for key, value in config.items():
            if isinstance(value, dict):
                if key not in data:
                    data[key] = {}
                self._from_dict(data[key], value)
            else:
                data[key] = value

    def _version_from_dict(self, data, config: dict, keys_=None, version_table=None):
        for key, value in config.items():
            keys = keys_ if keys_ else []
            keys.extend(key)
            if isinstance(value, dict):
                self._version_from_dict(data, value, keys.copy())
            else:  # 根据版本version表赋值配置文件
                map_key = '.'.join(keys)
                map_value = None
                if version_table:
                    map_value = version_table.get(map_key)
                if isinstance(map_value, (list, tuple)):
                    self._version_operate(data, key, value, map_key, map_value)
                    continue
                if map_value:
                    data_child, key = self._parser_prop(data, map_value, create_key=True)
                else:
                    data_child, key = self._parser_prop(data, map_key, create_key=True)
                data_child[key] = value

    def _version_operate(self, data, key, value, map_key, operates):
        modifier = {'key': key, 'value': value}
        for operate in operates:
            if not isinstance(operate, dict):
                operate = {'op': operate}

            op_key = operate['op']
            op_val = operate.get('value', None)
            if op_key == VersionOperate.NewKey:
                modifier['key'] = op_val
            elif op_key == VersionOperate.Remove:  # 拒绝这个配置
                modifier['key'] = None
                modifier['value'] = None
            elif op_key == VersionOperate.SetValue:
                modifier['value'] = op_val
            elif op_key == VersionOperate.Function:
                op_val(data, key, value, map_key)

        if modifier['key']:
            data_child, key = self._parser_prop(data, modifier['key'], create_key=True)
            data_child[key] = modifier['value']

    def _test_version(self, config_dict):
        """
        测试加载的配置文件是否具有新试配置储存结构，以及保存版本
        :param config_dict:
        :return:
        """
        return bool('name' in config_dict and 'version' in config_dict and 'config' in config_dict)

    def compatibility(self, config_dict, version):
        """
        兼容产品
        :param config_dict: 读取的配置文件字典
        :param version: 读取配置文件的版本元组
        :return:
        """


class FakeConfigModel:
    def __init__(self, app_dir: str, configs_dir: str, version_tuple: list):
        self._app_dir = app_dir
        self._configs_dir = configs_dir
        self._version_tuple = version_tuple
        self.undo_manager = UndoQueueManager()

    @property
    def configs_dir(self):
        return self._configs_dir

    @property
    def version_tuple(self):
        return self._version_tuple

    def get_dir(self, dir_name=''):
        """
        获取当前程序目录
        :param dir_name:
        :return:
        """
        return os.path.join(self._app_dir, dir_name)


class FakeConfig(Config):
    """
    使用该模拟配置文件，建立任意数量的配置文件副本，用于临时使用，或者操作配置文件
    """

    def __new__(cls, *args, **kwargs):
        return object.__new__(cls)

    def __init__(self, name, model: FakeConfigModel, data=None, config_path=None):
        super(FakeConfig, self).__init__(model)
        self.name = name
        if data is None:
            data = {}
        if isinstance(data, dict):
            self._data = data
        else:
            raise TypeError("data is dict type")
        self._config_path = config_path

    @classmethod
    def fromConfig(cls, config, model=None, duplicate=True):
        return FakeConfig(config._name, model if model else config.model,
                          config.to_dict() if duplicate else config._data)

    @property
    def config_path(self):
        if self._config_path:
            return self._config_path
        return super(FakeConfig, self).config_path

    @config_path.setter
    def config_path(self, value):
        self._config_path = value


def fake_config_demo():
    user_dir = os.getenv('USERPROFILE', os.path.expanduser('~'))
    desktop_dir = os.path.join(user_dir, "Desktop")
    if not os.path.isdir(desktop_dir):
        desktop_dir = os.path.join(os.path.expanduser('~'), 'Desktop')
    if not os.path.isdir(desktop_dir):
        desktop_dir = os.path.expanduser('~')
    app_dir = os.path.join(desktop_dir, 'app-demo')
    configs_dir = os.path.join(app_dir, 'configs')
    model = FakeConfigModel(app_dir, configs_dir, [0, 0, 0])
    config = FakeConfig("config", model)
    config.load_config()
    # print(config.get_prop("props"))
    # print(config.get_prop("props.prop"))
    # print(config.get_prop("props.data.value"))
    config.save_config()
    return config


if __name__ == "__main__":
    fake_config_demo()
