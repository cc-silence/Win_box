"""公共折叠组件的点击、绘制与动画所有权验证。"""
import tempfile
import unittest
from pathlib import Path
from PySide6.QtCore import Qt, QPropertyAnimation
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget,QVBoxLayout,QLabel
from modules.test_ui_scaling import test_application
from modules.ui_scale_manager import UiScaleManager
from modules.config_manager import ConfigManager
from modules.dialog_theme import build_base_stylesheet
from modules.common_widgets.collapsible_section import CollapsibleSection

class CollapsibleSectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=test_application()

    def test_click_keyboard_and_single_owned_animation(self):
        root=QWidget();layout=QVBoxLayout(root)
        section=CollapsibleSection('Section',expanded=False,parent=root)
        section.addWidget(QLabel('Content'));layout.addWidget(section)
        root.resize(500,200);root.show();self.app.processEvents()
        QTest.mouseClick(section.header_button,Qt.LeftButton)
        self.assertTrue(section.header_button.isChecked())
        section.set_expanded(True,animate=False)
        QTest.keyClick(section.header_button,Qt.Key_Space)
        self.assertFalse(section.header_button.isChecked())
        for index in range(40):section.set_expanded(bool(index%2))
        self.assertEqual(len(section.findChildren(QPropertyAnimation)),1)
        section.set_expanded(False,animate=False)
        self.assertTrue(section.content_frame.isHidden())
        section.set_expanded(True,animate=False)
        self.assertFalse(section.content_frame.isHidden())
        self.assertEqual(section.content_frame.maximumHeight(),16777215)
        root.close();root.deleteLater()

    def test_themes_scales_and_actual_chevron_paint(self):
        with tempfile.TemporaryDirectory() as directory:
            config=ConfigManager(Path(directory)/'settings.ini')
            root=QWidget();layout=QVBoxLayout(root)
            section=CollapsibleSection('Section',expanded=False,parent=root)
            section.addWidget(QLabel('Content'));layout.addWidget(section)
            root.resize(500,200);root.show()
            for light in (True,False):
                for level in (100,125,150,175,100):
                    scale=UiScaleManager(level);scale.publish(root);scale.apply_bound_metrics(root)
                    root.setStyleSheet(build_base_stylesheet(config,light,scale_manager=scale))
                    section.set_expanded(False,animate=False);self.app.processEvents()
                    collapsed=section.arrow_label.grab().toImage()
                    section.set_expanded(True,animate=False);self.app.processEvents()
                    expanded=section.arrow_label.grab().toImage()
                    self.assertNotEqual(collapsed,expanded)
                    self.assertEqual(section.arrow_label.width(),scale.px(12))
                    self.assertGreaterEqual(section.title_label.width(),section.title_label.fontMetrics().horizontalAdvance(section.title_label.text()))
            root.close();root.deleteLater()

    def test_header_has_no_hover_focus_or_pressed_frame(self):
        from PySide6.QtCore import QPoint
        with tempfile.TemporaryDirectory() as directory:
            config=ConfigManager(Path(directory)/'settings.ini')
            root=QWidget();layout=QVBoxLayout(root)
            section=CollapsibleSection('Section',expanded=False,parent=root);layout.addWidget(section)
            root.resize(500,200);root.show()
            for light in (True,False):
                root.setStyleSheet(build_base_stylesheet(config,light))
                section.set_expanded(False,animate=False)
                QTest.mouseMove(root,QPoint(490,190));section.header_button.clearFocus();self.app.processEvents()
                baseline=section.header_button.grab().toImage()
                QTest.mouseMove(section.header_button,section.header_button.rect().center())
                section.header_button.setFocus();self.app.processEvents()
                self.assertEqual(baseline,section.header_button.grab().toImage())
                QTest.mousePress(section.header_button,Qt.LeftButton);self.app.processEvents()
                self.assertEqual(baseline,section.header_button.grab().toImage())
                QTest.mouseRelease(section.header_button,Qt.LeftButton)
                section.set_expanded(False,animate=False)
            root.close();root.deleteLater()
