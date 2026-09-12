"""验证业务创建入口实际使用公共组件，而不仅是共用 QSS。"""

import importlib
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QListView
from .combo_box import CommonComboBox, ComboPopupDelegate


class ComboAdoptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_all_business_constructor_imports_use_common_class(self):
        modules = (
            "settings_pages.software_item_version_ui", "settings_pages.software_item_dialog",
            "settings_pages.global_settings_page", "settings_pages.command_item_dialog",
            "settings_pages.quick_settings_page", "main_pages.packet_capture.openwrt_capture_tab",
            "main_pages.packet_capture.openwrt.connection_section", "main_pages.packet_capture.openwrt.wps_dialog",
            "main_pages.packet_capture.openwrt.capture_tool_panel",
            "main_pages.packet_capture.crack.wordlist_tools_page",
            "main_pages.packet_capture.crack.crack_settings_page",
        )
        for name in modules:
            with self.subTest(module=name):
                constructor = importlib.import_module("modules." + name).QComboBox
                self.assertIs(constructor, CommonComboBox)
                combo = constructor()
                combo.addItem("First", "first")
                combo.addItem("Second", "second")
                changes = []
                combo.currentIndexChanged.connect(changes.append)
                combo.setCurrentIndex(1)
                self.assertEqual(combo.currentData(), "second")
                self.assertEqual(changes, [1])
                self.assertIsInstance(combo.view().itemDelegate(), ComboPopupDelegate)
                combo.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_replaced_gpu_view_and_centered_combo_keep_public_delegate(self):
        from modules.main_pages.packet_capture.crack.crack_settings_page import AdaptiveGpuCombo
        from .centered_combo import CenteredComboBox
        for constructor in (AdaptiveGpuCombo, CenteredComboBox):
            combo = constructor()
            self.assertIsInstance(combo, CommonComboBox)
            self.assertIsInstance(combo.view().itemDelegate(), ComboPopupDelegate)
            combo.set_light_theme(True)
            combo.setView(QListView(combo))
            self.assertTrue(combo.view().property("winboxComboPopup"))
            self.assertIsInstance(combo.view().itemDelegate(), ComboPopupDelegate)
            self.assertTrue(combo._popup_light)
            combo.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
