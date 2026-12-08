"""真实外壳方法和下载单元格缩放回归；不启动服务、不改用户配置。"""

import ast
import os
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QSize, QPoint
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QMainWindow, QTableWidget, QVBoxLayout, QWidget, QLabel

from modules.test_ui_scaling import test_application
from modules.ui_scale_manager import UiScaleManager


def color_bounds(image, rgb):
    points = [(x, y) for y in range(image.height()) for x in range(image.width())
              if image.pixelColor(x, y).rgb() == rgb]
    if not points:
        raise AssertionError("Expected painted color not found")
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


class ChromeScalingTests(unittest.TestCase):
    """调用 MainWindow 的正式构建、刷新方法，而不是只测 Designer 模板。"""

    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def test_actual_sidebar_and_title_icons(self):
        import main
        from modules.ui_main import Ui_MainWindow
        window = QMainWindow()
        window.ui = Ui_MainWindow()
        window.ui.setupUi(window)
        self.addCleanup(window.deleteLater)
        namespace = ast.parse(Path(main.__file__).read_text(encoding="utf-8"))
        spec = next(node.value for node in ast.walk(namespace) if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Attribute) and target.attr == "_sidebar_icon_specs"
                            for target in node.targets))
        window._sidebar_icon_specs = eval(compile(ast.Expression(spec), "sidebar-spec", "eval"), vars(main))
        for name in ("setupQuickLauncherButton", "_style_quick_command_button",
                     "setupMainMenuText", "_setup_sidebar_text_labels", "_set_sidebar_compact",
                     "_set_sidebar_selected_button", "refreshSidebarIcons", "setupThemeToggleButton",
                     "updateThemeToggleButton", "_init_proxy_toggle", "_apply_proxy_toggle_style",
                     "_apply_title_bar_scale", "_apply_logo", "_on_sidebar_animation_finished"):
            setattr(window, name, MethodType(getattr(main.MainWindow, name), window))
        window._on_host_mode_toggle = lambda _value: None
        window.scale_manager = UiScaleManager()
        window.current_theme_name = "light.qss"
        window.feature_policy = SimpleNamespace(host_mode=False)
        window.cleanup_feature = SimpleNamespace(page=None, button=None)
        window.quick_settings_page = window.settings_page = None
        with patch.object(main, "widgets", window.ui):
            window.setupQuickLauncherButton()
            window.setupMainMenuText()
            window._setup_sidebar_text_labels()
            window._set_sidebar_compact(True)
            window.setupThemeToggleButton()
            window._init_proxy_toggle()
            window.ui.titleLeftApp.hide()
            window.ui.titleLeftDescription.hide()
            window.resize(1450, 920)
            window.show()
            for theme in ("light.qss", "dark.qss"):
                window.current_theme_name = theme
                window.current_base_stylesheet = (Path(main.BASE_DIR) / "themes" / theme).read_text(encoding="utf-8")
                for level in (100, 175, 125, 150, 100):
                    scale = window.scale_manager = UiScaleManager(level)
                    scale.apply_application_font(self.app)
                    scale.apply_main_window(window)
                    window._apply_title_bar_scale()
                    window._apply_logo()
                    self.app.processEvents()
                    self.assertEqual(window.ui.contentTopBg.height(), scale.px(scale.CHROME_EDGE))
                    self.assertEqual(window.ui.topLogoInfo.height(), scale.px(scale.CHROME_EDGE))
                    self.assertEqual(window.ui.topLogo.size(), QSize(scale.px(40), scale.px(40)))
                    for compact in (False, True):
                        main.UIFunctions.toggleMenu(window, True)
                        self.assertEqual(window.animation.endValue(),
                                         scale.px(scale.CHROME_EDGE if compact else scale.NAV_EXPANDED_WIDTH))
                        window.animation.setCurrentTime(window.animation.duration())
                        self.app.processEvents()
                        logo = window.ui.topLogo
                        container = window.ui.topLogoInfo
                        if compact:
                            self.assertEqual(container.width(), window.ui.leftMenuBg.contentsRect().width())
                            self.assertEqual(window.ui.leftMenuBg.width(), window.ui.contentTopBg.height())
                        self.assertTrue(container.rect().contains(logo.geometry()))
                        self.assertLessEqual(abs(logo.geometry().center().x() - container.rect().center().x()), 1)
                        self.assertLessEqual(abs(logo.geometry().center().y() - container.rect().center().y()), 1)
                    for button, label in window._sidebar_icon_labels.items():
                        self.assertTrue(button.rect().contains(label.geometry()), (theme, level, button.objectName(), label.geometry(), button.rect()))
                        self.assertLessEqual(abs(label.geometry().center().y() - button.rect().center().y()), 1)
                        self.assertEqual(label.width(), scale.px(window._sidebar_icon_specs[button.objectName()][1]))
                        self.assertLessEqual(abs(label.geometry().center().x() - button.rect().center().x()), 1)
                        pixmap = label.pixmap()
                        self.assertAlmostEqual(pixmap.width() / pixmap.devicePixelRatio(), label.width(), delta=1)
                    for name in ("btn_software_download", "btn_software_update", "btn_new", "quickCommandBtn", "settingBtn"):
                        button = getattr(window.ui, name)
                        window._set_sidebar_selected_button(button)
                        self.app.processEvents()
                        # 从父容器截图取实际合成结果；单独 grab 按钮会把透明 margin 填成按钮调色板色。
                        parent_image = window.ui.leftMenuBg.grab().toImage()
                        position = button.mapTo(window.ui.leftMenuBg, QPoint())
                        dpr = button.devicePixelRatioF()
                        painted = parent_image.copy(round(position.x() * dpr), round(position.y() * dpr),
                                                    round(button.width() * dpr), round(button.height() * dpr))
                        bounds = color_bounds(painted, QColor("#E8F2FC" if theme == "light.qss" else "#30343A").rgb())
                        self.assertLessEqual(abs(bounds[2] - bounds[3]), 3 * button.devicePixelRatioF(), (theme, level, name, bounds))
                    for name in ("minimizeAppBtn", "maximizeRestoreAppBtn", "closeAppBtn"):
                        button = getattr(window.ui, name)
                        size = button.iconSize()
                        self.assertEqual(size.width(), scale.px(20))
                        pixmap = button.icon().pixmap(size)
                        self.assertAlmostEqual(pixmap.width() / pixmap.devicePixelRatio(), size.width(), delta=1)
                    knob = window.proxyToggle.grab().toImage()
                    bounds = color_bounds(knob, QColor("#333" if theme == "light.qss" else "#eee").rgb())
                    self.assertAlmostEqual(bounds[2] / window.proxyToggle.devicePixelRatioF(), 16 * level / 100, delta=2)
                    if os.environ.get("WINBOX_CHROME_SCREENSHOT") and theme == "light.qss" and level in (100, 175):
                        window.grab().save(os.environ["WINBOX_CHROME_SCREENSHOT"] + f"-{level}.png")
            window.close()

    def test_download_icon_container_and_row_resize_together(self):
        from modules.main_pages.download.download_row_builder import DownloadRowBuilder
        from modules.main_pages.download.download_ui_helpers import SOFTWARE_ROW_HEIGHT
        from modules.main_pages.base_page_styles import light_base_page_stylesheet
        root = QWidget()
        root.resize(900, 350)
        layout = QVBoxLayout(root)
        table = QTableWidget(1, 1, root)
        layout.addWidget(table)
        node = {"type": "software", "name": "下载软件图标测试"}
        page = SimpleNamespace(table=table, scale_manager=UiScaleManager(), rows=[{"node": node, "row": 0}])
        builder = DownloadRowBuilder(page)
        pixmap = QPixmap(128, 128)
        pixmap.fill(QColor("#2389bc"))
        builder._themed_software_icon = lambda _node: QIcon(pixmap)
        cell = builder.software_name_widget(node)
        table.setCellWidget(0, 0, cell)
        table.setColumnWidth(0, 750)
        root.show()
        for level in (100, 175, 125, 100):
            scale = page.scale_manager = UiScaleManager(level)
            root.setStyleSheet(light_base_page_stylesheet("", scale))
            builder.refresh_software_name_icons()
            self.app.processEvents()
            label = cell.findChild(QLabel, "downloadSoftwareIcon")
            self.assertEqual(label.size(), QSize(scale.px(26), scale.px(26)))
            self.assertTrue(cell.rect().contains(label.geometry()))
            self.assertEqual(table.rowHeight(0), scale.px(SOFTWARE_ROW_HEIGHT))
            image = label.grab().toImage()
            self.assertEqual(color_bounds(image, QColor("#2389bc").rgb())[2:], (image.width(), image.height()))
        root.close()
        root.deleteLater()


if __name__ == "__main__":
    unittest.main()
