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
