"""设置编辑器缩放回归：隔离配置，验证真实控件几何及绘制，不启动业务任务。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QTreeWidgetItem, QStyle, QStyleOptionViewItem

from modules.test_ui_scaling import test_application
from modules.ui_scale_manager import UiScaleManager
from modules.dialog_theme import build_base_stylesheet
from modules.config_manager import ConfigManager
from modules.settings_pages.dialog_form_helpers import _FormLabel


class EditorScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def test_download_editor_labels_and_screen_bounds(self):
        from modules.settings_pages import software_item_dialog as module
        from modules.config_services.software_items_manager import SoftwareItemsConfigManager
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            config = ConfigManager(directory / "settings.ini")
            items = SoftwareItemsConfigManager(path=directory / "items.json")
            updates = module.UpdateSettingsManager(path=directory / "updates.json")
            root = QWidget()
            try:
                for light in (True, False):
                    for level in (100, 125, 150, 175):
                        scale = UiScaleManager(level)
                        scale.publish(root)
                        root.setStyleSheet(build_base_stylesheet(config, light, scale_manager=scale))
                        with patch.object(module, "UpdateSettingsManager", return_value=updates):
                            dialog = module.SoftwareItemDialog(items, parent=root)
                        dialog.show()
                        self.app.processEvents()
                        labels = dialog.findChildren(_FormLabel)
                        self.assertGreater(len(labels), 5)
                        positions = dialog.update_position_list
                        self.assertEqual(positions.height(), scale.px(120))
                        if positions.count():
                            self.assertGreaterEqual(positions.viewport().height(), positions.sizeHintForRow(0) * min(2, positions.count()))
                        for label in labels:
                            if not label.wordWrap():
                                self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()), (level, label.text()))
                        available = root.screen().availableGeometry()
                        self.assertLessEqual(dialog.width(), available.width())
                        self.assertLessEqual(dialog.height(), available.height())
                        self.assertTrue(dialog.rect().contains(dialog.close_btn.mapTo(dialog, dialog.close_btn.rect().center())))
                        dialog.grab()
                        dialog.close()
                        dialog.deleteLater()
                        self.app.processEvents()
            finally:
                root.deleteLater()

    def test_populated_editing_cards(self):
        from modules.settings_pages.quick_settings_page import QuickSettingsGridWidget, QuickSettingsGridItem
        from modules.config_services.quick_settings_manager import QuickSettingsItem
        with tempfile.TemporaryDirectory() as directory:
            config = ConfigManager(Path(directory) / "settings.ini")
            root = QWidget()
            layout = QVBoxLayout(root)
            grids = [QuickSettingsGridWidget(root), QuickSettingsGridWidget(root, metrics={
                "width": 100, "height": 100, "icon_size": 40, "label_height": 34})]
            for grid in grids:
                layout.addWidget(grid)
                grid.set_items([QuickSettingsItem(name="清理虚拟机磁盘空间", target_type="bat", target_path="test.bat")])
            root.resize(1300, 900)
            root.show()
            for light in (True, False):
                for level in (100, 125, 150, 175, 100):
                    scale = UiScaleManager(level)
                    scale.publish(root)
                    root.setStyleSheet(build_base_stylesheet(config, light, scale_manager=scale))
                    for _ in range(3):
                        self.app.processEvents()
                    for grid in grids:
                        card = grid._grid_layout.itemAt(0).widget()
                        self.assertIsInstance(card, QuickSettingsGridItem)
                        self.assertGreaterEqual(card.name_label.height(), card.name_label.fontMetrics().lineSpacing() * 2)
                        self.assertTrue(card.rect().contains(card.name_label.geometry()))
                        self.assertTrue(card.rect().contains(card.icon_label.geometry()))
                        self.assertLess(card.icon_label.geometry().bottom(), card.name_label.geometry().top())
                        self.assertEqual(grid._grid_layout.itemAt(1).widget().size(), card.size())
                    root.grab()
            root.close()
            root.deleteLater()

    def test_common_dialog_and_file_editor_buttons_stay_visible(self):
        from modules.common_widgets import common_dialogs
        from modules.settings_pages.shortcut_file_dialog import ShortcutFileDialog
        with tempfile.TemporaryDirectory() as directory:
            config = ConfigManager(Path(directory) / "settings.ini")
            root = QWidget()
            for level in (100, 125, 150, 175):
                scale = UiScaleManager(level)
                scale.publish(root)
                root.setStyleSheet(build_base_stylesheet(config, True, scale_manager=scale))
                with patch.object(common_dialogs, "ConfigManager", return_value=config):
                    dialogs = [common_dialogs.ConfirmDialog("确认操作", "确定继续吗？", root),
                               common_dialogs.MessageDialog("操作提示", "详细信息\n" * 30, root),
                               ShortcutFileDialog("file", parent=root)]
                for dialog in dialogs:
                    dialog.show()
                    self.app.processEvents()
                    for index in range(dialog.button_layout.count()):
                        button = dialog.button_layout.itemAt(index).widget()
                        if button is not None:
                            self.assertLessEqual(button.mapTo(dialog, button.rect().bottomRight()).y(), dialog.height(), (level, type(dialog).__name__))
                            self.assertGreaterEqual(button.height(), button.fontMetrics().height())
                    self.assertLessEqual(dialog.height(), root.screen().availableGeometry().height())
                    dialog.close()
                    dialog.deleteLater()
                    self.app.processEvents()
            root.deleteLater()

    def test_theme_text_color_is_not_background_color(self):
        from modules.dialog_theme import extract_selector_property
        style = "QWidget { background-color: #ffffff; color: #555555; }"
        self.assertEqual(extract_selector_property(style, "QWidget", "color", ""), "#555555")
        self.assertEqual(extract_selector_property(style, "QWidget", "background-color", ""), "#ffffff")

    def test_placeholder_theme_font_and_lazy_inputs(self):
        """真实命令弹窗和后建输入框共用弱化提示色，主题切换不丢失。"""
        from PySide6.QtGui import QPalette, QColor
        from PySide6.QtWidgets import QLineEdit, QTextEdit, QPlainTextEdit
        from modules.common_widgets.input_appearance import install_input_appearance
        from modules.settings_pages import command_item_dialog as module
        appearance = install_input_appearance(self.app)
        self.assertIs(appearance, install_input_appearance(self.app))
        with tempfile.TemporaryDirectory() as directory:
            config = ConfigManager(Path(directory) / "settings.ini")
            root = QWidget()
            self.addCleanup(root.deleteLater)
            for light in (True, False, True):
                for level in (100, 125, 150, 175):
                    scale = UiScaleManager(level)
                    scale.apply_application_font(self.app)
                    scale.publish(root)
                    with patch.object(module, "ConfigManager", return_value=config):
                        dialog = module.CommandItemDialog(root)
                    self.addCleanup(dialog.deleteLater)
                    dialog.setStyleSheet(build_base_stylesheet(config, light, scale_manager=scale))
                    dialog.show()
                    self.app.processEvents()
                    args, workdir = dialog.args_edit, dialog.workdir_edit
                    expected = QColor("#5f697d" if light else "#8f9aaa")
                    self.assertEqual(args.font().family(), workdir.font().family())
                    self.assertEqual(args.font().pointSize(), workdir.font().pointSize())
                    for field in (args, workdir):
                        for group in (QPalette.Active, QPalette.Inactive):
                            self.assertEqual(field.palette().color(group, QPalette.PlaceholderText),
                                             expected)
                        self.assertNotEqual(field.palette().color(QPalette.PlaceholderText),
                                            field.palette().color(QPalette.Text))
                    # 后创建的原生多行/单行控件也必须自动覆盖，不依赖表单辅助函数。
                    for cls in (QLineEdit, QTextEdit, QPlainTextEdit):
                        field = cls(dialog)
                        field.setPlaceholderText("placeholder")
                        field.resize(320, 70)
                        field.show()
                        self.app.processEvents()
                        for next_light in (not light, light):
                            field.setStyleSheet(build_base_stylesheet(
                                config, next_light, theme_name="light.qss" if next_light else "dark.qss",
                                scale_manager=scale))
                            self.app.processEvents()
                            self.assertEqual(field.palette().color(QPalette.PlaceholderText),
                                             QColor("#5f697d" if next_light else "#8f9aaa"))
                        field.close()
                        field.deleteLater()
                    # 颜色应在实际绘制中出现，而不只是保存在调色板属性中。
                    args.setPlaceholderText("placeholder")
                    image = args.grab().toImage()
                    rgb = args.palette().color(QPalette.PlaceholderText).rgb()
                    self.assertTrue(any(image.pixelColor(x, y).rgb() == rgb
                                        for y in range(image.height()) for x in range(image.width())))
                    args.setText("example --flag")
                    args.setEnabled(False)
                    args.setEnabled(True)
                    self.assertEqual(args.text(), "example --flag")
                    self.assertEqual(args.palette().color(QPalette.PlaceholderText),
                                     expected)
                    dialog.close()

    def test_large_png_keeps_original_resolution(self):
        from PySide6.QtGui import QImage, QColor, QIcon
        from modules.settings_pages.quick_settings_page import _icon_pixmap_from_path
        from modules.icon_utils import get_theme_icon, _small_vector_icon
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "icon_settings.png"
            image = QImage(512, 512, QImage.Format_ARGB32)
            image.fill(QColor("red"))
            image.save(str(path))
            self.assertIsNone(_small_vector_icon(str(path), QColor("black")))
            self.assertEqual(get_theme_icon(str(path), False).availableSizes(), QIcon(str(path)).availableSizes())
            pixmap = _icon_pixmap_from_path(str(path), 150, 2.0)
            self.assertEqual(pixmap.width(), 300)
            self.assertEqual(pixmap.devicePixelRatio(), 2.0)

    def test_host_mode_checkbox_render_and_toggle(self):
        from modules.settings_pages.update_settings_page import build_update_page
        from PySide6.QtTest import QTest
        with tempfile.TemporaryDirectory() as directory:
            config = ConfigManager(Path(directory) / "settings.ini")
            root = QWidget()
            owner = SimpleNamespace(pages=root)
            page = build_update_page(owner)
            layout = QVBoxLayout(root)
            layout.addWidget(page)
            view = owner.update_positions_list
            item = QTreeWidgetItem(["测试位置", ""])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(1, Qt.Unchecked)
            view.addTopLevelItem(item)
            root.resize(1200, 950)
            root.show()
            widths = []
            for light in (True, False):
                for level in (100, 175):
                    scale = UiScaleManager(level)
                    scale.publish(root)
                    root.setStyleSheet(build_base_stylesheet(config, light, scale_manager=scale))
                    self.app.processEvents()
                    item.setCheckState(1, Qt.Unchecked)
                    index = view.model().index(0, 1)
                    option = QStyleOptionViewItem()
                    option.initFrom(view)
                    view.itemDelegateForColumn(1).initStyleOption(option, index)
                    option.rect = view.visualRect(index)
                    rect = view.style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, option, view)
                    widths.append(rect.width())
                    before = view.viewport().grab().toImage()
                    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=rect.center())
                    self.app.processEvents()
                    self.assertEqual(item.checkState(1), Qt.Checked)
                    after = view.viewport().grab().toImage()
                    self.assertNotEqual(before, after)
                    dpr = after.devicePixelRatio()
                    center, corner = rect.center(), rect.topLeft()
                    self.assertNotEqual(after.pixelColor(round(center.x() * dpr), round(center.y() * dpr)),
                                        after.pixelColor(round(corner.x() * dpr), round(corner.y() * dpr)))
            self.assertGreater(widths[1], widths[0])
            root.close()
            root.deleteLater()


if __name__ == "__main__":
    unittest.main()
