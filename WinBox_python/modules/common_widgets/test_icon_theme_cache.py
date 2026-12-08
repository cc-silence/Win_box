"""公共图标缓存及亮色样式转换的实际像素、资源和失败恢复回归。"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap, QPixmapCache
from PySide6.QtWidgets import QApplication

from modules import dialog_theme, icon_utils, resources_rc  # noqa: F401


TEMP_ROOT = Path(os.environ["LOCALAPPDATA"]) / "Temp" / "opencode"
RESOURCE = ":/icons/images/icons/icon_close.png"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M4 4L20 20M20 4L4 20" stroke="white" stroke-width="2"/></svg>'


class IconCacheTests(unittest.TestCase):
    """真实 Qt 图像参与绘制；不启动主窗口或系统操作。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        QPixmapCache.clear()
        icon_utils.clear_icon_cache()

    def test_repeat_clone_and_new_size_use_bounded_qt_cache(self):
        engine = icon_utils._VectorIconEngine(SVG, QColor("#555555"))
        with patch.object(engine._renderer, "render", wraps=engine._renderer.render) as render:
            first = engine.pixmap(QSize(20, 20), QIcon.Normal, QIcon.Off)
            for _ in range(20):
                self.assertEqual(first.toImage(), engine.pixmap(QSize(20, 20), QIcon.Normal, QIcon.Off).toImage())
            self.assertEqual(render.call_count, 1)
            clone = engine.clone()
            with patch.object(clone._renderer, "render", side_effect=AssertionError("duplicate render")):
                self.assertEqual(first.toImage(), clone.pixmap(QSize(20, 20), QIcon.Normal, QIcon.Off).toImage())
            engine.pixmap(QSize(35, 35), QIcon.Normal, QIcon.Off)
            self.assertEqual(render.call_count, 2)
            QPixmapCache.clear()
            self.assertEqual(first.toImage(), engine.pixmap(QSize(20, 20), QIcon.Normal, QIcon.Off).toImage())
            self.assertEqual(render.call_count, 3)

    def test_cache_eviction_does_not_change_rendering(self):
        original_limit = QPixmapCache.cacheLimit()
        try:
            QPixmapCache.setCacheLimit(1)
            engine = icon_utils._VectorIconEngine(SVG)
            with patch.object(engine._renderer, "render", wraps=engine._renderer.render) as render:
                first = engine.pixmap(QSize(64, 64), QIcon.Normal, QIcon.Off)
                second = engine.pixmap(QSize(64, 64), QIcon.Normal, QIcon.Off)
            self.assertEqual(render.call_count, 2)
            self.assertEqual(first.toImage(), second.toImage())
        finally:
            QPixmapCache.setCacheLimit(original_limit)

    def test_cached_paint_matches_fresh_paint_at_all_scales_and_modes(self):
        for light in (False, True):
            for name in ("icon_close.png", "cil-settings.png", "cil-folder.png"):
                icon = icon_utils.get_theme_icon(":/icons/images/icons/" + name, light)
                for dpr in (1.0, 1.25, 1.5, 1.75, 2.0):
                    for mode in (QIcon.Normal, QIcon.Disabled, QIcon.Active, QIcon.Selected):
                        with self.subTest(light=light, name=name, dpr=dpr, mode=mode):
                            images = []
                            QPixmapCache.clear()
                            for _ in range(2):
                                target = QPixmap(round(24 * dpr), round(24 * dpr))
                                target.setDevicePixelRatio(dpr)
                                target.fill(Qt.transparent)
                                painter = QPainter(target)
                                icon.paint(painter, 0, 0, 24, 24, Qt.AlignCenter, mode, QIcon.Off)
                                painter.end()
                                images.append(target.toImage())
                            self.assertEqual(images[0], images[1])
                            self.assertTrue(any(images[0].pixelColor(x, y).alpha()
                                                for x in range(images[0].width())
                                                for y in range(images[0].height())))

    def test_existing_disk_icon_does_not_recreate_directory(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            output = Path(directory) / "icons"
            generated = icon_utils.generate_dark_icon_file(RESOURCE, output)
            image = QImage(generated)
            self.assertFalse(image.isNull())
            opaque_pixels = 0
            for x in range(image.width()):
                for y in range(image.height()):
                    color = image.pixelColor(x, y)
                    if color.alpha() > 0:
                        self.assertEqual(color.red(), color.green())
                        self.assertEqual(color.green(), color.blue())
                    if color.alpha() == 255:
                        self.assertEqual(color.red(), 85)
                        opaque_pixels += 1
            self.assertGreater(opaque_pixels, 0)
            with patch.object(Path, "mkdir", side_effect=AssertionError("duplicate mkdir")):
                self.assertEqual(generated, icon_utils.generate_dark_icon_file(RESOURCE, output))

    def test_missing_and_failed_disk_images_can_recover(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            output = Path(directory) / "icons"
            missing = ":/icons/images/icons/nonexistent.png"
            self.assertEqual(missing, icon_utils.generate_dark_icon_file(missing, output))
            self.assertFalse(output.exists())
            with patch.object(QImage, "save", return_value=False):
                self.assertEqual(RESOURCE, icon_utils.generate_dark_icon_file(RESOURCE, output))
            self.assertTrue(Path(icon_utils.generate_dark_icon_file(RESOURCE, output)).is_file())


class ThemeIconCacheTests(unittest.TestCase):
    """只缓存成功转换；原生资源未注册、磁盘失败时不固化错误。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.saved = dict(dialog_theme._LIGHT_ICON_URL_CACHE)
        dialog_theme._LIGHT_ICON_URL_CACHE.clear()

    def tearDown(self):
        dialog_theme._LIGHT_ICON_URL_CACHE.clear()
        dialog_theme._LIGHT_ICON_URL_CACHE.update(self.saved)

    def test_only_referenced_icons_are_generated_once(self):
        text = f"QPushButton {{ image: url({RESOURCE}); }}"
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            target = Path(directory) / "icon.png"
            target.write_bytes(b"test")
            with patch.object(icon_utils, "generate_dark_icon_file", return_value=str(target)) as generate:
                first = dialog_theme.replace_light_theme_qss_icons(text)
                self.assertNotIn(RESOURCE, first)
                for _ in range(20):
                    self.assertEqual(first, dialog_theme.replace_light_theme_qss_icons(text))
                self.assertEqual(generate.call_count, 1)

    def test_failed_conversion_is_not_cached_and_can_retry(self):
        text = f"QPushButton {{ image: url({RESOURCE}); }}"
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            target = Path(directory) / "icon.png"
            with patch.object(icon_utils, "generate_dark_icon_file", side_effect=[RESOURCE, str(target)]) as generate:
                self.assertEqual(text, dialog_theme.replace_light_theme_qss_icons(text))
                self.assertEqual(dialog_theme._LIGHT_ICON_URL_CACHE, {})
                self.assertNotEqual(text, dialog_theme.replace_light_theme_qss_icons(text))
                self.assertEqual(generate.call_count, 2)

    def test_styles_without_resource_references_skip_icon_work(self):
        with patch.object(icon_utils, "generate_dark_icon_file", side_effect=AssertionError("unused icon")):
            self.assertEqual("QLabel { color: red; }", dialog_theme.replace_light_theme_qss_icons("QLabel { color: red; }"))


if __name__ == "__main__":
    unittest.main()
