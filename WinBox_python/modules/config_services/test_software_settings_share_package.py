"""软件设置分享包双份导出回归。

双份存储下导出必须取主/镜像中较新的副本：镜像缺失（如只读目录安装）或
主副本缺失时都不能导出空配置；老单文件模式行为保持不变。
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import modules.config_manager as config_manager_module
from modules.config_manager import ConfigManager, DownloadConfigManager
from modules.config_services import proxy_config_manager as proxy_module
from modules.config_services.proxy_config_manager import ProxyConfigManager
from modules.config_services.software_settings_share_package import (
    SoftwareSettingsSharePackageManager,
)


class SharePackageDualExportTests(unittest.TestCase):
    """双份存储分享包导出：镜像/主副本缺失时从另一份读取。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="share-export-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.primary = self.root / "appdata"
        self.mirror = self.root / "mirror"
        self.env = patch.dict(os.environ, {"WINBOX_USER_CONFIG_DIR": str(self.primary)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.settings_patch = patch.object(
            config_manager_module, "SETTINGS_FILE", self.mirror / "settings.ini")
        self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)
        self.download_patch = patch.object(
            config_manager_module, "DOWNLOAD_FILE", self.mirror / "download.ini")
        self.download_patch.start()
        self.addCleanup(self.download_patch.stop)
        self.proxy_patch = patch.object(
            proxy_module, "PROXY_CONFIG_FILE", self.mirror / "proxy_config.json")
        self.proxy_patch.start()
        self.addCleanup(self.proxy_patch.stop)

    def _share(self):
        return SoftwareSettingsSharePackageManager(
            ConfigManager(), DownloadConfigManager(), ProxyConfigManager())

    def _seed_entries(self):
        config = ConfigManager().load()
        config.set("ui", "theme", "dark.qss")
        ConfigManager().save(config)
        proxy = ProxyConfigManager()
        proxy.set_level("primary", {
            "http_host": "127.0.0.1", "http_port": "8118", "socks_host": "", "socks_port": ""})
        proxy.save()

    def test_export_still_works_when_mirror_missing(self):
        """只读目录安装：镜像不存在，导出必须从主副本读出配置。"""
        self._seed_entries()
        (self.mirror / "settings.ini").unlink(missing_ok=True)
        (self.mirror / "proxy_config.json").unlink(missing_ok=True)

        manifest = self._share()._build_manifest()
        self.assertIn("theme = dark.qss", manifest["settings_ini"])
        self.assertIn("127.0.0.1", manifest["proxy_config_json"])

    def test_export_falls_back_to_mirror_when_primary_missing(self):
        """主副本缺失时导出必须从镜像读出配置。"""
        self._seed_entries()
        shutil.rmtree(self.primary, ignore_errors=True)

        manifest = self._share()._build_manifest()
        self.assertIn("theme = dark.qss", manifest["settings_ini"])
        self.assertIn("127.0.0.1", manifest["proxy_config_json"])

    def test_single_file_mode_exports_that_file(self):
        """显式传路径（老单文件模式）导出行为不变。"""
        file_path = self.root / "manual_settings.ini"
        manager = ConfigManager(file_path)
        config = manager.load()
        config.set("ui", "theme", "dark.qss")
        manager.save(config)

        share = SoftwareSettingsSharePackageManager(
            manager, DownloadConfigManager(), ProxyConfigManager())
        manifest = share._build_manifest()
        self.assertIn("theme = dark.qss", manifest["settings_ini"])


    def test_import_strips_internal_meta_section(self):
        """旧分享包若携带仲裁元信息段，合并时必须剥离，避免保存后重复段损坏。"""
        share = self._share()
        manifest = {
            "settings_ini": "[ui]\ntheme = dark.qss\n"
                            "[winbox_meta]\nlast_write_ms = 1\nschema_version = 1\n",
            "download_ini": "",
            "proxy_config_json": "",
        }
        merged = share._merge_settings_ini(manifest)
        self.assertFalse(merged.has_section("winbox_meta"))

        manager = ConfigManager()
        manager.save(merged)
        for name in ("settings.ini",):
            text = (self.primary / name).read_text(encoding="utf-8")
            self.assertEqual(text.count("[winbox_meta]"), 1)
            text = (self.mirror / name).read_text(encoding="utf-8")
            self.assertEqual(text.count("[winbox_meta]"), 1)
        self.assertEqual(manager.load().get("ui", "theme"), "dark.qss")

    def test_export_import_round_trip(self):
        """导出→合并→保存→读取全链路：导入值在双份仲裁下胜出。"""
        self._seed_entries()
        share = self._share()
        manifest = share._build_manifest()

        merged = share._merge_settings_ini(manifest)
        manager = ConfigManager()
        manager.save(merged)
        self.assertEqual(manager.load().get("ui", "theme"), "dark.qss")


if __name__ == "__main__":
    unittest.main()