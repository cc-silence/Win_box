"""Application icon resource and scale checks using isolated configuration."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import struct
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImage
from modules.desktop_shell.application_icon import ICON_PATH, application_icon
from modules.desktop_shell.tray_controller import TrayController
from scripts.build_app_icon import ICON_SIZES
from test_independence import IndependenceTests


class ApplicationIconTests(unittest.TestCase):
    setUpClass = classmethod(IndependenceTests.setUpClass.__func__)
    setUp = IndependenceTests.setUp
    tearDown = IndependenceTests.tearDown

    def test_window_title_scale_and_original_color(self):
        self.assertTrue(ICON_PATH.is_file())
        expected = application_icon().pixmap(QSize(32, 32)).toImage()
        self.assertFalse(expected.isNull())
        self.assertEqual(self.window.windowIcon().pixmap(QSize(32, 32)).toImage(), expected)
        for light in (True, False):
            self.window.light_theme = light
            for scale in (100, 125, 150, 175):
                self.window.set_appearance(scale, "default", "ask")
                self.app.processEvents()
                icon = self.window.title_icon
                self.assertTrue(icon.renderer().isValid())
                self.assertEqual(icon.size(), QSize(round(24 * scale / 100), round(24 * scale / 100)))
                self.assertLessEqual(abs(icon.geometry().center().y() - self.window.title_bar.rect().center().y()), 1)
                self.assertLess(icon.geometry().right(), self.window.title_label.geometry().left())
                self.assertTrue(icon.testAttribute(Qt.WA_TransparentForMouseEvents))
                self.assertEqual(self.window.windowIcon().pixmap(QSize(32, 32)).toImage(), expected)
            self.window.set_appearance(100, "default", "ask")
            self.app.processEvents()
            output = Path("build/ui-review")
            output.mkdir(parents=True, exist_ok=True)
            self.window.title_bar.grab().save(str(output / ("app-icon-light.png" if light else "app-icon-dark.png")))

    def test_tray_receives_application_icon_without_recoloring(self):
        icon = application_icon()
        with patch("modules.desktop_shell.tray_controller.QSystemTrayIcon") as tray_type:
            tray_type.isSystemTrayAvailable.return_value = True
            tray = TrayController(icon, lambda: None, lambda: None, self.app)
            forwarded = tray_type.call_args.args[0]
            self.assertEqual(forwarded.cacheKey(), icon.cacheKey())
            tray.close()

    def test_ico_all_resolutions_and_release_resource(self):
        content = Path("icon.ico").read_bytes()
        self.assertEqual(struct.unpack_from("<HHH", content), (0, 1, len(ICON_SIZES)))
        icon = QIcon("icon.ico")
        self.assertFalse(icon.isNull())
        for index, expected_size in enumerate(ICON_SIZES):
            width, height, _, _, planes, depth, length, offset = struct.unpack_from("<BBBBHHII", content, 6 + index * 16)
            self.assertEqual((width or 256, height or 256), (expected_size, expected_size))
            self.assertEqual((planes, depth), (1, 32))
            frame = QImage.fromData(content[offset:offset + length], "PNG")
            self.assertEqual(frame.size(), QSize(expected_size, expected_size))
            self.assertTrue(frame.hasAlphaChannel())
            self.assertFalse(icon.pixmap(expected_size, expected_size).isNull())
        spec = Path("CrackTool.spec").read_text(encoding="utf-8")
        self.assertIn(ICON_PATH.name, spec)
        self.assertIn('icon="icon.ico"', spec)


if __name__ == "__main__":
    unittest.main()
