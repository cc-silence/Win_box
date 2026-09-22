"""软件设置分享包：导出/导入全局设置、下载设置和代理设置。

主要作用：将 settings.ini、download.ini、proxy_config.json 打包为 .winboxsoftwareset
分享包，支持跨版本导入时自动合并缺失的配置字段。

调用方式：
- SoftwareSettingsSharePackageManager(config_manager, download_config_manager,
    proxy_config_manager, show_message, confirm, get_save_file_name, get_open_file_name)
- export_settings(parent)：弹出保存对话框，导出当前三份配置文件。
- import_settings(parent)：弹出打开对话框，读取并合并配置，返回合并后的三份配置数据。

导入策略：
- INI 文件（settings.ini, download.ini）：以当前版本默认值为底，用户旧值覆盖缺失字段。
- JSON 文件（proxy_config.json）：一级/二级代理各自独立合并，缺失字段补默认值。
"""

from __future__ import annotations

import copy
import json
import zipfile
from configparser import ConfigParser
from datetime import datetime
from pathlib import Path

from .config_merge import merge_ini_config, merge_json_defaults
from .config_store import META_INI_SECTION
from .proxy_config_manager import DEFAULT_LEVEL_DATA


PACKAGE_TYPE = "winboxsoftwaresettings"
SUFFIX = ".winboxsoftwareset"
VERSION = 1


class SoftwareSettingsSharePackageManager:
    """软件设置分享包管理器。

    参数：
        config_manager：ConfigManager 实例，管理 settings.ini。
        download_config_manager：DownloadConfigManager 实例，管理 download.ini。
        proxy_config_manager：ProxyConfigManager 实例，管理 proxy_config.json。
        show_message：消息弹窗回调 (parent, title, message) -> None。
        confirm：确认弹窗回调 (parent, title, message) -> bool。
        get_save_file_name：保存文件对话框回调。
        get_open_file_name：打开文件对话框回调。
    副作用：
        export_settings 会写入磁盘文件；import_settings 只读取和合并，不直接写盘。
    """

    def __init__(
        self,
        config_manager,
        download_config_manager,
        proxy_config_manager,
        show_message=None,
        confirm=None,
        get_save_file_name=None,
        get_open_file_name=None,
    ):
        self.config_manager = config_manager
        self.download_config_manager = download_config_manager
        self.proxy_config_manager = proxy_config_manager
        self.show_message = show_message or (lambda *_: None)
        self.confirm = confirm or (lambda *_: True)
        self.get_save_file_name = get_save_file_name or (lambda *_: (None, None))
        self.get_open_file_name = get_open_file_name or (lambda *_: (None, None))

    @staticmethod
    def _newest_ini_text(manager):
        """读取配置两份副本中较新的一份正文；都不存在时返回空字符串。"""

        pair = getattr(manager, "_pair", None)
        if pair is not None:
            text = pair.read_newest_ini_text()
            return text if text is not None else ""
        if manager.path.is_file():
            return manager.path.read_text(encoding="utf-8")
        return ""

    @staticmethod
    def _newest_json_text(manager):
        """读取配置两份副本中较新的一份并序列化；都不存在时返回空字符串。"""

        pair = getattr(manager, "_pair", None)
        if pair is not None:
            data = pair.read_newest_json()
            if data is None:
                return ""
            return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if manager.path.is_file():
            return manager.path.read_text(encoding="utf-8")
        return ""

    def export_settings(self, parent):
        """导出三份配置文件为 .winboxsoftwareset 分享包。

        返回值：True 表示导出成功，False 表示用户取消或导出失败。
        副作用：弹出文件保存对话框，写入 ZIP 文件。
        """
        file_path, _ = self.get_save_file_name(
            parent,
            "导出软件设置",
            str(Path.home() / "WinBox软件设置.winboxsoftwareset"),
            f"WinBox 软件设置 (*{SUFFIX})",
        )
        if not file_path:
            return False
        if not str(file_path).lower().endswith(SUFFIX):
            file_path = f"{file_path}{SUFFIX}"

        try:
            manifest = self._build_manifest()
            self._write_package(Path(file_path), manifest)
        except Exception as error:
            self.show_message(parent, "导出失败", str(error))
            return False

        self.show_message(parent, "导出完成", "已导出软件设置（全局设置、下载设置、代理设置）。")
        return True

    def import_settings(self, parent):
        """从 .winboxsoftwareset 分享包导入并合并配置。

        返回值：(ok, result) 元组。ok 为 True 时 result 包含合并后的三份配置数据：
        {
            "settings_config": ConfigParser,
            "download_config": ConfigParser,
            "proxy_config": dict,
        }
        ok 为 False 时 result 为 None。
        副作用：弹出文件打开对话框；不直接写盘，由调用方决定何时保存。
        """
        file_path, _ = self.get_open_file_name(
            parent,
            "导入软件设置",
            str(Path.home()),
            f"WinBox 软件设置 (*{SUFFIX})",
        )
        if not file_path:
            return False, None

        if not self.confirm(
            parent,
            "确认导入",
            "导入软件设置会合并当前全局设置、下载设置和代理设置。\n\n"
            "同名配置项会使用导入内容替换；新版本新增的配置项会保留当前默认值。\n\n"
            "确定继续导入吗？",
        ):
            return False, None

        try:
            manifest = self._read_package(Path(file_path))
        except Exception as error:
            self.show_message(parent, "导入失败", str(error))
            return False, None

        try:
            settings_config = self._merge_settings_ini(manifest)
            download_config = self._merge_download_ini(manifest)
            proxy_config = self._merge_proxy_config(manifest)
        except Exception as error:
            self.show_message(parent, "导入失败", f"配置合并出错：{error}")
            return False, None

        self.show_message(
            parent,
            "导入完成",
            "已合并软件设置。点击「确定」后保存，点击「取消」放弃本次导入。",
        )
        return True, {
            "settings_config": settings_config,
            "download_config": download_config,
            "proxy_config": proxy_config,
        }

    def _build_manifest(self):
        """读取当前三份配置文件，构建 manifest dict。"""
        manifest = {
            "package_type": PACKAGE_TYPE,
            "version": VERSION,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }

        # settings.ini 内容：双份存储时取主/镜像中较新的副本，镜像只读缺失也能导出。
        manifest["settings_ini"] = self._newest_ini_text(self.config_manager)

        # download.ini 内容
        manifest["download_ini"] = self._newest_ini_text(self.download_config_manager)

        # proxy_config.json 内容
        manifest["proxy_config_json"] = self._newest_json_text(self.proxy_config_manager)

        return manifest

    def _write_package(self, package_path, manifest):
        """将 manifest 写入 ZIP 文件。"""
        package_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    def _read_package(self, package_path):
        """读取 ZIP 中的 manifest.json 并返回 dict。"""
        with zipfile.ZipFile(package_path, "r") as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        if manifest.get("package_type") != PACKAGE_TYPE:
            raise ValueError("分享包类型不正确，请确认选择的是软件设置分享包。")
        return manifest

    def _merge_settings_ini(self, manifest):
        """将导入的 settings.ini 内容合并到当前版本默认配置上。"""
        user_config = ConfigParser()
        user_config.read_dict(self.config_manager.DEFAULTS)
        ini_text = manifest.get("settings_ini", "")
        if ini_text:
            user_config.read_string(ini_text)
        # 分享包里的元信息段是仲裁用的内部时间戳，不能带进业务配置；
        # 否则保存时会和新打的时间戳形成重复段，导致该副本被判损坏。
        if user_config.has_section(META_INI_SECTION):
            user_config.remove_section(META_INI_SECTION)
        # 确保缺失的 key 被补上
        merge_ini_config(user_config, self.config_manager.DEFAULTS)
        return user_config

    def _merge_download_ini(self, manifest):
        """将导入的 download.ini 内容合并到当前版本默认配置上。"""
        user_config = ConfigParser()
        user_config.read_dict(self.download_config_manager.DEFAULTS)
        ini_text = manifest.get("download_ini", "")
        if ini_text:
            user_config.read_string(ini_text)
        # 同上：剥离仲裁用的内部元信息段，防止保存后出现重复段。
        if user_config.has_section(META_INI_SECTION):
            user_config.remove_section(META_INI_SECTION)
        merge_ini_config(user_config, self.download_config_manager.DEFAULTS)
        return user_config

    def _merge_proxy_config(self, manifest):
        """合并代理配置：导入的一级/二级代理覆盖当前值，缺失字段补默认值。"""
        json_text = manifest.get("proxy_config_json", "")
        if json_text:
            try:
                user_data = json.loads(json_text)
            except (json.JSONDecodeError, UnicodeDecodeError):
                user_data = {}
        else:
            user_data = {}

        self.proxy_config_manager._ensure_loaded()
        current = copy.deepcopy(self.proxy_config_manager.to_dict())

        for level in ("primary", "secondary"):
            if level in user_data and isinstance(user_data[level], dict):
                current[level] = merge_json_defaults(user_data[level], DEFAULT_LEVEL_DATA)
            elif level not in current:
                current[level] = dict(DEFAULT_LEVEL_DATA)

        return current
