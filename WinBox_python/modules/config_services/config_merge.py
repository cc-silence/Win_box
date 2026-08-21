"""配置合并工具。

主要作用：提供 INI 和 JSON 配置的向前合并能力，确保旧版本配置导入新版本时，
缺失的字段自动补上当前版本的默认值，用户已有的设置不被覆盖。

使用场景：
- 导入旧版本导出的配置包时，合并到当前版本的默认配置上。
- 软件升级后直接拷贝旧配置文件，启动时自动补全新版本新增字段。

调用方式：
- merge_ini_config(user_config, defaults)：INI 配置合并。
- merge_json_defaults(user_data, default_data)：JSON 配置递归合并。
"""

from __future__ import annotations

from configparser import ConfigParser


def merge_ini_config(user_config, defaults):
    """以默认值为底，用户值覆盖，缺失的 key 自动补默认值。

    参数：
        user_config：用户已有的 ConfigParser 对象（可能缺少新版本新增的 section 或 key）。
        defaults：当前版本默认值 dict，格式为 {section: {key: value}}。
    返回值：
        合并后的 ConfigParser 对象（原地修改 user_config 并返回）。
    副作用：
        会修改 user_config 对象，新增缺失的 section 和 key。
    """
    for section, section_defaults in defaults.items():
        if not isinstance(section_defaults, dict):
            continue
        if not user_config.has_section(section):
            user_config.add_section(section)
        for key, default_value in section_defaults.items():
            if not user_config.has_option(section, key):
                user_config.set(section, key, str(default_value))
    return user_config


def merge_json_defaults(user_data, default_data):
    """递归合并 JSON dict：同名 key 用用户值，新 key 用默认值。

    参数：
        user_data：用户已有的 dict（可能缺少新版本新增的字段）。
        default_data：当前版本默认值 dict。
    返回值：
        合并后的新 dict。原 dict 不被修改。
    副作用：
        无。
    注意：
        list 类型用用户值整体替换，不做元素级合并（列表顺序和内容由业务层决定）。
        嵌套 dict 递归合并。
    """
    if not isinstance(user_data, dict):
        return _deep_copy_dict(default_data)
    if not isinstance(default_data, dict):
        return _deep_copy_dict(user_data)

    result = {}
    all_keys = set(default_data.keys()) | set(user_data.keys())
    for key in all_keys:
        if key in user_data and key in default_data:
            user_val = user_data[key]
            default_val = default_data[key]
            if isinstance(user_val, dict) and isinstance(default_val, dict):
                result[key] = merge_json_defaults(user_val, default_val)
            else:
                result[key] = _deep_copy_value(user_val)
        elif key in user_data:
            result[key] = _deep_copy_value(user_data[key])
        else:
            result[key] = _deep_copy_value(default_data[key])
    return result


def _deep_copy_dict(d):
    """深拷贝 dict，递归处理嵌套 dict。"""
    result = {}
    for key, value in d.items():
        result[key] = _deep_copy_value(value)
    return result


def _deep_copy_value(value):
    """深拷贝单个值，dict 递归处理。"""
    if isinstance(value, dict):
        return _deep_copy_dict(value)
    if isinstance(value, list):
        return [_deep_copy_value(item) for item in value]
    return value
