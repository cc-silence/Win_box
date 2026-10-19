"""缩放缺陷定向回归：表头持久化、窗口状态和实际圆角绘制；不启动下载服务。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import QWidget, QTableWidget, QStyle, QStyleOptionSlider

from modules.test_ui_scaling import test_application
from modules.ui_scale_manager import UiScaleManager
from modules.config_manager import ConfigManager


class ScaleRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def test_download_columns_scale_and_reload(self):
        from modules.common_widgets.left_resize_header import LeftResizeHeaderView
        from modules.main_pages.download.download_table_layout import DownloadTableLayoutManager
        with tempfile.TemporaryDirectory() as directory:
            table = QTableWidget(1, 7)
            table.resize(700, 300)
            header = LeftResizeHeaderView(Qt.Horizontal, 6, (0,), {0: 60, 6: 250}, table)
            table.setHorizontalHeader(header)
            page = SimpleNamespace(table=table, config_manager=ConfigManager(Path(directory) / "settings.ini"),
                                   scale_manager=UiScaleManager(), _resizable_columns=(0, 6),
                                   _applying_column_widths=False, _column_width_save_timer=SimpleNamespace(start=lambda _: None))
            manager = DownloadTableLayoutManager(page)
            header.sectionResized.connect(manager.schedule_column_width_save)
            table.show()
            for level in (100, 125, 150, 175, 100):
                page.scale_manager = UiScaleManager(level)
                manager.apply_default_column_widths()
                self.app.processEvents()
                for column, width in enumerate((370, 110, 110, 0, 70, 70, 250)):
                    self.assertEqual(table.columnWidth(column), (page.scale_manager.px(width) if width else 0), (level, column))
                self.assertTrue(table.isColumnHidden(3))
            table.setColumnWidth(0, 300)
            self.app.processEvents()
            manager.save_column_widths()
            saved = page.config_manager.load()
            self.assertEqual(saved.getint("software_download_table", "column_0"), 300)
            page.scale_manager = UiScaleManager(175)
            manager.apply_default_column_widths()
            self.app.processEvents()
            self.assertEqual(table.columnWidth(0), 525)
            header.sectionResized.disconnect(manager.schedule_column_width_save)
            restored = DownloadTableLayoutManager(page)
            restored.apply_default_column_widths()
            self.assertEqual(table.columnWidth(0), 525)
            table.close()
            table.deleteLater()

    def test_download_filename_width_migrates_once_to_software(self):
        from modules.main_pages.download.download_table_layout import DownloadTableLayoutManager
        with tempfile.TemporaryDirectory() as directory:
            config_manager=ConfigManager(Path(directory)/"settings.ini")
            config=config_manager.load()
            section="software_download_table"
            if not config.has_section(section):config.add_section(section)
            config.set(section,"widths_version","5")
            config.set(section,"column_0","260")
            config.set(section,"column_3","180")
            config.set(section,"column_6","280")
            config_manager.save(config)
            page=SimpleNamespace(config_manager=config_manager,_resizable_columns=(0,6))
            manager=DownloadTableLayoutManager(page)
            self.assertEqual(manager.load_column_widths(),{0:440,6:280})
            manager._logical_widths=manager.load_column_widths()
            manager.save_column_widths()
            self.assertEqual(manager.load_column_widths(),{0:440,6:280})
            self.assertEqual(config_manager.load().get(section,"widths_version"),"6")

    def test_restore_focus_preserves_window_state(self):
        from modules.settings_pages.quick_settings_page import _restore_parent_window
        root = QWidget()
        for state in (Qt.WindowMaximized, Qt.WindowFullScreen):
            root.setWindowState(state)
            root.show()
            self.app.processEvents()
            _restore_parent_window(root)
            self.assertEqual(root.windowState(), state)
            host = SimpleNamespace(window_frame=QWidget(root))
            _restore_parent_window(host)
            self.assertEqual(root.windowState(), state)
        root.close()
        root.deleteLater()

    def test_task_and_zoom_icons_are_scalable(self):
        from modules.icon_utils import get_theme_icon
        for name in ("cil-media-play.png", "cil-media-pause.png", "cil-x.png", "cil-zoom-in.png", "cil-zoom-out.png", "cil-link-alt.png"):
            for light in (True, False):
                for size in (18, 32, 64):
                    pixmap = get_theme_icon(":/icons/images/icons/" + name, light).pixmap(QSize(size, size))
                    self.assertGreaterEqual(pixmap.width(), size, name)
                    image = pixmap.toImage()
                    if name == "cil-link-alt.png":
                        self.assertTrue(all(image.pixelColor(0, y).alpha() == 0 and image.pixelColor(image.width() - 1, y).alpha() == 0 for y in range(image.height())))

    def test_slider_handle_is_round_at_all_scales(self):
        from modules.quick_settings.quick_settings_icon_size_selector import IconSizeSelector
        from modules.main_pages.base_page_styles import light_base_page_stylesheet, dark_base_page_stylesheet
        root = QWidget()
        control = IconSizeSelector((64, 96, 128, 160, 192), 128, root)
        slider = control.slider
        slider.show()
        root.resize(650, 200)
        root.show()
        for light in (True, False):
            for level in (100, 125, 150, 175):
                scale = UiScaleManager(level)
                scale.publish(root)
                root.setStyleSheet(light_base_page_stylesheet("", scale) if light else dark_base_page_stylesheet(scale))
                control.set_light_theme(light)
                self.app.processEvents()
                option = QStyleOptionSlider()
                slider.initStyleOption(option)
                rect = slider.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider)
                image = slider.grab().toImage()
                dpr = image.devicePixelRatio()
                center = image.pixelColor(round(rect.center().x() * dpr), round(rect.center().y() * dpr))
                corner = image.pixelColor(round(rect.left() * dpr), round(rect.top() * dpr))
                self.assertNotEqual(center, corner, (light, level, rect))
        root.close()
        root.deleteLater()


if __name__ == "__main__":
    unittest.main()
