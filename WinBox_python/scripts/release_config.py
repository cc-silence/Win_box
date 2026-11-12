"""发布配置只从独立默认目录收集，禁止读取源码运行配置。"""
from configparser import ConfigParser
import json
from pathlib import Path
import re

CONFIG_FILES = (
    "settings.ini", "download.ini", "proxy_config.json", "app_update.json",
    "software_items.json", "update_settings.json", "quick_settings.json",
    "command_items.json", "shortcut_files.json", "download_state.json", "aria2.session",
)

def _files(tree, prefix=""):
    """递归枚举目录或 ZIP 路径，返回相对文件名集合。"""
    found = set()
    for child in tree.iterdir():
        name = prefix + child.name
        if child.is_dir():
            found.update(_files(child, name + "/"))
        else:
            found.add(name)
    return found

def _value(path):
    """按声明格式读取配置，不忽略内容差异或元信息。"""
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError(f"Release configuration is too large: {path.name}")
    text = raw.decode("utf-8")
    if path.name.endswith(".json"):
        return json.loads(text)
    if path.name.endswith(".ini"):
        parser = ConfigParser()
        parser.read_string(text)
        return {section: dict(parser[section]) for section in parser.sections()}
    return text

def validate_defaults(root):
    """验证固定默认配置白名单、格式和个人信息边界，缺失时直接停止打包。"""
    base = Path(root) / "release_defaults/config"
    if not base.is_dir():
        raise ValueError("Missing release_defaults/config; runtime config must never be used as fallback")
    names = _files(base)
    if names != set(CONFIG_FILES):
        raise ValueError(f"Invalid release defaults inventory: missing={sorted(set(CONFIG_FILES)-names)}, extra={sorted(names-set(CONFIG_FILES))}")
    def inspect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"_winbox", "winbox_meta"}:
                    raise ValueError("Release defaults contain user write metadata")
                if key.casefold() in {"password", "private_key", "passphrase", "secret", "private_key_path", "trusted_host_fingerprints"} and item and not (key.casefold() == "password" and isinstance(item, bool)):
                    raise ValueError(f"Release defaults contain identity state: {key}")
                inspect(item)
        elif isinstance(value, list):
            for item in value:
                inspect(item)
        elif isinstance(value, str) and re.search(r"(?i)[a-z]:[\\/]users[\\/]", value):
            raise ValueError("Release defaults contain a machine user path")
    for name in CONFIG_FILES:
        path = base / name
        if path.is_symlink() or not path.resolve().is_relative_to(base.resolve()):
            raise ValueError(f"Invalid release default path: {name}")
        inspect(_value(path))
    return base

OFFICIAL_CONFIG_FILES = ("software_items.json", "update_settings.json", "quick_settings.json", "command_items.json")


def official_config_sources(root):
    """Validate the publisher-maintained configuration before including it in a release."""
    from modules.app_update_services.official_config_merge import CONFIG_NAMES, merge_config
    if tuple(CONFIG_NAMES) != OFFICIAL_CONFIG_FILES:
        raise ValueError("Official configuration inventory mismatch")
    sources = {}
    def inspect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"_winbox", "winbox_meta"}:
                    raise ValueError("Official configuration contains user write metadata")
                if key.casefold() in {"password", "private_key", "passphrase", "secret", "private_key_path", "trusted_host_fingerprints"} and item and not (key.casefold() == "password" and isinstance(item, bool)):
                    raise ValueError("Official configuration contains identity state: " + key)
                inspect(item)
        elif isinstance(value, list):
            for item in value: inspect(item)
        elif isinstance(value, str) and re.search(r"(?i)[a-z]:[\\/]users[\\/]", value):
            raise ValueError("Official configuration contains a machine user path")
    for name in OFFICIAL_CONFIG_FILES:
        path = Path(root) / "config" / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Missing official configuration: " + name)
        data = _value(path)
        inspect(data)
        merge_config(name, {}, data)
        sources[name] = path
    return sources


def release_config_datas(root):
    """为 PyInstaller 返回显式默认配置清单，不收集运行目录的备份或任何新文件。"""
    base = validate_defaults(root)
    official = official_config_sources(root)
    return [(str(official.get(name, base / name)), (Path("config") / Path(name).parent).as_posix()) for name in CONFIG_FILES]

def verify_release_config(config, root):
    """逐文件比较最终目录或 ZIP 与固定默认值，防止构建自检写入个人设置。"""
    base = validate_defaults(root)
    names = _files(config)
    if names != set(CONFIG_FILES):
        raise ValueError(f"Release config inventory differs from defaults: missing={sorted(set(CONFIG_FILES)-names)}, extra={sorted(names-set(CONFIG_FILES))}")
    official = official_config_sources(root)
    for name in CONFIG_FILES:
        if _value(config / name) != _value(official.get(name, base / name)):
            raise ValueError(f"Release configuration differs from fixed defaults: {name}")
