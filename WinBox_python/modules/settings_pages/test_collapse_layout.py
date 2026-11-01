"""\u771f\u5b9e\u8f6f\u4ef6\u8bbe\u7f6e\u6298\u53e0\u52a8\u753b\u7684\u6eda\u52a8\u5e03\u5c40\u56de\u5f52\u3002"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QWidget, QLayout
from modules.test_ui_scaling import test_application
from modules.config_manager import ConfigManager
from modules.config_services.software_items_manager import SoftwareItemsConfigManager
from modules.dialog_theme import build_base_stylesheet
from modules.ui_scale_manager import UiScaleManager
from modules.common_widgets.bounce_scroll_area import BounceScrollArea
from modules.settings_pages import software_item_dialog as editor


class SettingsCollapseLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def test_expand_does_not_squeeze_preceding_sections(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            config = ConfigManager(directory / 'settings.ini')
            items = SoftwareItemsConfigManager(path=directory / 'items.json')
            updates = editor.UpdateSettingsManager(path=directory / 'updates.json')
            for light in (True, False):
                for level in (100, 150):
                    with self.subTest(light=light, scale=level):
                        root = QWidget()
                        scale = UiScaleManager(level)
                        scale.publish(root)
                        root.setStyleSheet(build_base_stylesheet(config, light, scale_manager=scale))
                        with patch.object(editor, 'UpdateSettingsManager', return_value=updates):
                            dialog = editor.SoftwareItemDialog(items, parent=root)
                        try:
                            section = dialog.update_section
                            section.set_expanded(False, animate=False)
                            dialog.show()
                            for _ in range(6):
                                self.app.processEvents()
                            page = dialog.findChild(BounceScrollArea)
                            bar = page.verticalScrollBar()
                            bar.setValue(bar.maximum())
                            self.app.processEvents()
                            initial = section.header_button.mapTo(page.viewport(), QPoint()).y()
                            initial_basic = dialog.basic_section.height()
                            section.set_expanded(True)
                            section._section_anim.pause()
                            positions = []
                            for elapsed in range(0, 181, 15):
                                section._section_anim.setCurrentTime(elapsed)
                                self.app.processEvents()
                                positions.append(section.header_button.mapTo(page.viewport(), QPoint()).y())
                                self.assertEqual(dialog.basic_section.height(), initial_basic)
                            self.assertTrue(all(abs(y-initial) <= 1 for y in positions), (initial, positions))
                            section.set_expanded(False)
                            section._section_anim.pause()
                            for elapsed in range(0, 181, 15):
                                section._section_anim.setCurrentTime(elapsed)
                                self.app.processEvents()
                                self.assertEqual(dialog.basic_section.height(), initial_basic)
                            # Tab navigation and the existing animation remain available.
                            self.assertTrue(section.header_button.focusPolicy())
                            section.set_expanded(True, animate=False)
                            self.assertEqual(section.content_frame.maximumHeight(), 16777215)
                        finally:
                            dialog.close()
                            dialog.deleteLater()
                            root.deleteLater()
                            self.app.processEvents()

if __name__ == '__main__':
    unittest.main()
