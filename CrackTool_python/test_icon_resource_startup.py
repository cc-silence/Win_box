"""Cold-process tests: never rely on a light-theme test registering resources first."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


def probe(route):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    with tempfile.TemporaryDirectory(prefix="wikey-icons-") as tmp:
        os.environ["CRACKTOOL_USER_CONFIG_DIR"] = str(Path(tmp) / "user")
        os.environ["CRACKTOOL_CONFIG_DIR"] = str(Path(tmp) / "mirror")
        from PySide6.QtCore import qInstallMessageHandler
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication
        app = QApplication([])
        app.setQuitOnLastWindowClosed(False)
        warnings = []
        previous = qInstallMessageHandler(lambda kind, context, message: warnings.append(message))
        try:
            if route == "icon":
                from modules.icon_utils import get_theme_icon
                for name in ("cil-check-alt.png", "cil-arrow-bottom.png", "cil-folder.png", "cil-zoom-in.png"):
                    resource = ":/icons/images/icons/" + name
                    assert not QImage(resource).isNull(), resource
                    assert not get_theme_icon(resource, False).pixmap(24, 24).isNull(), resource
            elif route == "theme":
                from modules.config_manager import ConfigManager
                from modules.dialog_theme import build_base_stylesheet
                from PySide6.QtWidgets import QWidget, QVBoxLayout, QComboBox, QCheckBox
                window = QWidget()
                layout = QVBoxLayout(window)
                combo = QComboBox(window)
                combo.addItem("test")
                check = QCheckBox("test", window)
                check.setChecked(True)
                layout.addWidget(combo)
                layout.addWidget(check)
                stylesheet = build_base_stylesheet(ConfigManager(Path(tmp) / "test.ini"), False, "dark.qss")
                import re
                urls = re.findall(r"url[(](:[^)]*)[)]", stylesheet)
                assert urls, "Expected embedded icon URLs in dark stylesheet"
                for url in urls:
                    assert not QImage(url.strip()).isNull(), url
                window.setStyleSheet(stylesheet)
                window.show()
                app.processEvents()
                window.grab()
                window.close()
            else:
                from modules.config_manager import ConfigManager
                manager = ConfigManager()
                config = manager.load()
                config.set("ui", "theme", "dark.qss")
                manager.save(config)
                from modules.crack_services.crack_service import CrackService
                from modules.desktop_shell.crack_application import CrackWindow
                service = CrackService()
                window = CrackWindow(service, smoke=True)
                try:
                    assert not window.light_theme
                    window.show()
                    for scale in (100, 175):
                        window.set_appearance(scale, "default", "ask")
                        for index in range(window.page.crack_tab.tabs.count()):
                            window.page.crack_tab.tabs.setCurrentIndex(index)
                            app.processEvents()
                            window.grab()
                    for name in ("cil-check-alt.png", "cil-arrow-bottom.png"):
                        assert not QImage(":/icons/images/icons/" + name).isNull()
                finally:
                    service.shutdown()
                    window.page.dispose()
                    window._exiting = True
                    window.close()
                    app.processEvents()
            bad = [message for message in warnings
                   if "Could not create pixmap" in message or "Painter not active" in message]
            assert not bad, bad
            print("ICON_COLD_START_OK", route, flush=True)
        finally:
            qInstallMessageHandler(previous)


class IconResourceStartupTests(unittest.TestCase):
    def check_route(self, route):
        result = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--probe", route],
                                capture_output=True, text=True, encoding="utf-8", timeout=35)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ICON_COLD_START_OK " + route, result.stdout)

    def test_icon_api_registers_before_first_load(self):
        self.check_route("icon")

    def test_dark_theme_only_registers_qss_resources(self):
        self.check_route("theme")

    def test_saved_dark_theme_cold_start_all_five_pages(self):
        self.check_route("window")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        probe(sys.argv[2])
    else:
        unittest.main()
