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
            self.assertEqual(page.openwrt_tab.tabs.count(), 6)
            self.assertEqual(page.openwrt_tab.tabs.currentIndex(), 0)
            self.assertEqual([page.openwrt_tab.tabs.tabText(i) for i in range(6)],
                ["路由器登录","信号管理","抓包","抓包设置","文件管理","路由器终端"])
            login=page.openwrt_tab.login_page
            layout=login.scroll_area.widget().layout()
            self.assertEqual(layout.indexOf(login.compatible_tools.card),layout.indexOf(login.dependencies.card)+1)
            self.assertFalse(page.openwrt_tab.files_page.isWindow())
            for light in (True, False):
                page.set_light_theme(light, force=True)
                for scale in UiScaleManager.GLOBAL_LEVELS:
                    page.scale_manager.global_scale = scale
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


    def test_file_icons_keep_actual_theme_after_view_toggle(self):
        with tempfile.TemporaryDirectory() as temp:
            service=CaptureService()
            page=PacketCapturePage(service,scale_manager=UiScaleManager(),settings_manager=settings.CaptureSettingsManager(Path(temp)/'router.json'),light_theme=True)
            files=page.openwrt_tab.files_page
            try:
                for light in (True,False,True):
                    page.set_light_theme(light,force=True)
                    self.assertEqual(files.light_theme,light)
                    keys=[button.icon().cacheKey() for button in files.buttons]
                    for _ in range(2):files._toggle_view(False)
                    for index,button in enumerate(files.buttons):
                        if button is not files._view_buttons[False]:
                            self.assertEqual(button.icon().cacheKey(),keys[index])
                        image=button.icon().pixmap(20,20).toImage()
                        colors=[image.pixelColor(x,y).red() for x in range(image.width()) for y in range(image.height()) if image.pixelColor(x,y).alpha()>128]
                        self.assertTrue(colors)
                        if light:self.assertLess(max(colors),160)
                        else:self.assertGreater(max(colors),220)
            finally:
                page.dispose();service.shutdown();page.deleteLater();service.deleteLater()
                self.app.processEvents()
