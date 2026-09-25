"""路由器独立页面回归；不发起连接或修改真实用户配置。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from modules.capture_services.capture_service import CaptureService
from modules.config_services import capture_settings_manager as settings
from modules.main_pages.packet_capture_page import PacketCapturePage
from modules.ui_scale_manager import UiScaleManager


class RouterOnlyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_has_no_crack_service_or_outer_tabs(self):
        with tempfile.TemporaryDirectory() as temp:
            service = CaptureService()
            manager = settings.CaptureSettingsManager(Path(temp) / "router.json")
            page = PacketCapturePage(service, scale_manager=UiScaleManager(), settings_manager=manager)
            self.assertFalse(hasattr(page, "tabs"))
            self.assertFalse(hasattr(page, "crack_service"))
            self.assertEqual(page.openwrt_tab.tabs.count(), 4)
            self.assertEqual(page.openwrt_tab.tabs.currentIndex(), 0)
            for light in (True, False):
                page.set_light_theme(light, force=True)
                page.apply_scale()
            page.dispose()
            service.shutdown()
            page.deleteLater()
            service.deleteLater()
            self.app.processEvents()
            self.assertNotIn("modules.crack_services.crack_service", sys.modules)

    def test_save_never_creates_crack_config(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.dict(os.environ, {"WINBOX_USER_CONFIG_DIR": str(root / "user")}), \
                 patch.object(settings, "CAPTURE_MIRROR_DIR", root / "mirror"):
                manager = settings.CaptureSettingsManager()
                data = manager.load()
                self.assertNotIn("crack", data)
                data["openwrt"]["host"] = "router.example"
                manager.save(data)
                self.assertEqual(manager.load()["openwrt"]["host"], "router.example")
                self.assertFalse(list(root.rglob("crack*")))
                self.assertTrue((root / "mirror/openwrt_settings.json").exists())


if __name__ == "__main__":
    unittest.main()
