"""常用脚本页面的隔离刷新验证，不运行脚本或写入用户配置。"""

import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from shiboken6 import isValid

from modules.config_services.quick_settings_manager import QuickSettingsItem, icon_size_layout
from modules.quick_settings import quick_settings_confirmation_dialog as confirmation
from modules.quick_settings import quick_settings_main_page as quick
from modules.ui_scale_manager import UiScaleManager


class QuickSettingsRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = QWidget()
        self.scale = UiScaleManager()
        self.scale.publish(self.root)
        self.items = [QuickSettingsItem("Group", "separator", "", entry_type="separator", item_id="group")]
        self.items += [QuickSettingsItem(f"Probe {index}", "exe", "not-executed.exe", item_id=str(index))
                       for index in range(12)]
        self.manager = Mock()
        self.manager.get_icon_size.return_value = 64
        self.manager.get_items.side_effect = lambda: list(self.items)
        with patch.object(quick, "QuickSettingsManager", return_value=self.manager), patch.object(quick, "_icon_from_path", return_value=QIcon()):
            self.page = quick.QuickSettingsMainPage(self.root, scale_manager=self.scale)
        QVBoxLayout(self.root).addWidget(self.page)
        self.root.resize(1000, 700)
        self.root.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def widgets(self):
        return [self.page.grid_layout.itemAt(index).widget() for index in range(self.page.grid_layout.count())]

    def dispose(self):
        self.root.close()
        self.root.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_reflow_and_sidebar_animation_reuse_existing_widgets(self):
        original = self.widgets()
        columns = self.page._rendered_layout_key[0]
        with patch.object(self.page.manager, "get_items", side_effect=AssertionError("unnecessary reload")):
            for new_columns in (columns + 1, 1, columns):
                with patch.object(self.page, "_columns_for_size", return_value=new_columns):
                    self.page._refresh_grid()
                    self.assertEqual(self.widgets(), original)
            self.page.set_sidebar_resizing(True)
            self.page._refresh_grid()
            self.assertTrue(self.page._layout_refresh_pending)
            self.page.set_sidebar_resizing(False)
            self.assertEqual(self.widgets(), original)

    def test_same_column_resize_updates_separator_without_recreating_tiles(self):
        original = self.widgets()
        columns = self.page._rendered_layout_key[0]
        viewport = self.page.grid_scroll.viewport()
        viewport.resize(viewport.width() + 9, viewport.height())
        with patch.object(self.page, "_columns_for_size", return_value=columns):
            self.page._refresh_grid()
        self.assertEqual(original, self.widgets())
        self.assertEqual(original[0].width(), viewport.width())

    def test_reload_updates_data_releases_old_widgets_and_handles_empty_items(self):
        for _ in range(5):
            old = self.widgets()
            self.page.reload_items()
            self.assertIsNot(old[0], self.widgets()[0])
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertTrue(all(not isValid(widget) for widget in old))
        self.items.clear()
        self.page.reload_items()
        self.assertEqual(self.page.grid_layout.count(), 0)
        self.assertFalse(self.page.grab().isNull())

    def test_theme_scale_and_narrow_view_remain_renderable(self):
        for level in (100, 150, 175, 100):
            self.scale = UiScaleManager(level)
            self.scale.publish(self.root)
            self.page.scale_manager = self.scale
            for light in (False, True):
                # 生成的主题小图标用资源路径代替，隔离测试不写入项目图片目录。
                with patch.object(quick, "generate_dark_icon_file", return_value=":/icons/images/icons/cil-arrow-bottom.png"):
                    self.page.set_light_theme(light)
                    self.page.apply_scale()
                self.root.resize(440, 700)
                self.app.processEvents()
                self.assertEqual(self.page._rendered_layout_key[0], self.page._columns_for_size(icon_size_layout(64)))
                for widget in self.widgets()[1:]:
                    self.assertEqual(widget.width(), self.scale.px(icon_size_layout(64)["button_width"]))
                    self.assertTrue(widget.rect().contains(widget._name_label.geometry()))
                self.assertFalse(self.page.grab().isNull())

    def test_same_slider_notch_does_not_repeat_configuration_save(self):
        selector = self.page.icon_size_selector
        self.manager.set_icon_size.reset_mock()
        for raw in (65, 66, 67, 80, 79):
            selector.slider.setValue(raw)
        self.manager.set_icon_size.assert_not_called()
        selector.slider.setValue(96)
        self.manager.set_icon_size.assert_called_once_with(96)
        for raw in (95, 97, 100):
            selector.slider.setValue(raw)
        self.manager.set_icon_size.assert_called_once_with(96)

    def test_error_dialogs_release_even_when_exec_raises(self):
        button = self.widgets()[1]
        with patch.object(quick.QuickSettingsExecutor, "run", return_value=(False, "Probe failure")), patch.object(quick, "MessageDialog") as factory:
            factory.return_value.exec.side_effect = RuntimeError("dialog failure")
            with self.assertRaisesRegex(RuntimeError, "dialog failure"):
                button._run_target()
            factory.return_value.deleteLater.assert_called_once()
            self.assertFalse(button._launch_pending)
        item = QuickSettingsItem("Probe", "exe", "not-executed.exe", confirmation_required=True)
        with patch.object(confirmation, "MessageDialog") as factory:
            self.assertFalse(confirmation.confirm_script_run(item, self.root))
            factory.return_value.deleteLater.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
