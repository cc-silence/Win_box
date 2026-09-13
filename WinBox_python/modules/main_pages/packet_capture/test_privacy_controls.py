"""隐私图标的真实绘制和点击回归；离屏运行，不修改配置或启动任务。"""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QPoint, QEvent
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from modules.main_pages.info_panel import InfoPanel
from modules.crack_services.models import CrackTarget
from .capture_page_styles import CapturePageStyleManager
from .crack.crack_target_table import CrackTargetTable
from .openwrt.privacy_header_view import eye_rect
from .openwrt.access_point_table import AccessPointTable


class PrivacyControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not QFontDatabase.families():
            font = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "msyh.ttc")
            if QFontDatabase.addApplicationFont(font) < 0:
                raise unittest.SkipTest("Application font unavailable for pixel assertions")

    def stylesheet(self, light):
        return CapturePageStyleManager(SimpleNamespace(scale_manager=None))._capture_stylesheet(light)

    def test_screen_silhouette_has_empty_display_stand_and_hidden_slash(self):
        """按主题按钮实际颜色验证三档像素尺寸的屏幕、支架与隐藏斜线。"""
        panel = InfoPanel(floating_zoom_controls=True)
        try:
            for light in (False, True):
                panel.setStyleSheet(self.stylesheet(light))
                panel.set_light_theme(light)
                panel.ensurePolished()
                panel._refresh_visibility_icon()
                for size in (18, 23, 27):
                    with self.subTest(light=light, size=size):
                        panel.set_content_hidden(False)
                        shown = panel.visibility_btn.icon().pixmap(size, size).toImage()
                        panel.set_content_hidden(True)
                        hidden = panel.visibility_btn.icon().pixmap(size, size).toImage()
                        # Normalized samples allow antialiasing at fractional scaling.
                        for x, y in ((6, 4), (18, 4), (2, 10), (22, 10), (12, 19), (9, 21)):
                            self.assertGreater(shown.pixelColor(
                                int(x * shown.width() / 24), int(y * shown.height() / 24)
                            ).alpha(), 30)
                        for x in range(9, 15):
                            for y in range(9, 14):
                                self.assertEqual(shown.pixelColor(
                                    int(x * shown.width() / 24), int(y * shown.height() / 24)
                                ).alpha(), 0)
                        self.assertGreater(hidden.pixelColor(
                            hidden.width() // 2, hidden.height() // 2
                        ).alpha(), 100)
                        self.assertNotEqual(shown, hidden)
        finally:
            panel.deleteLater()

    def test_header_icons_are_painted_and_click_toggles_only_requested_column(self):
        tree = CrackTargetTable()
        target = CrackTarget(hash_file="fixture", ssid="Example", bssid="02:11:22:33:44:55")
        tree.set_targets((target,))
        tree.resize(1000, 250)
        tree.show()
        try:
            for light in (False, True):
                tree.setStyleSheet(self.stylesheet(light))
                tree.set_light_theme(light)
                tree.set_masked(False, False)
                self.app.processEvents()
                header = tree.header()
                for column in (2, 3):
                    rect = eye_rect(header._section_rect(column))
                    header.set_eye_sections(())
                    empty = header.viewport().grab(rect).toImage()
                    header.set_eye_sections((2, 3))
                    shown = header.viewport().grab(rect).toImage()
                    difference = sum(empty.pixel(x, y) != shown.pixel(x, y)
                                     for x in range(shown.width()) for y in range(shown.height()))
                    self.assertGreater(difference, 15, (light, column))
                    QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
                    self.assertTrue(header.is_masked(column))
                    self.assertNotEqual(shown, header.viewport().grab(rect).toImage())
                    self.assertNotEqual(tree.topLevelItem(0).text(column), target.ssid if column == 2 else target.bssid)
                    QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
                    self.assertFalse(header.is_masked(column))
                    self.assertEqual(tree.topLevelItem(0).text(column), target.ssid if column == 2 else target.bssid)
        finally:
            tree.close()
            tree.deleteLater()

    def test_hidden_body_retains_messages_and_controls_after_resize_and_theme(self):
        panel = InfoPanel(floating_zoom_controls=True)
        panel.resize(500, 260)
        panel.show()
        try:
            for light in (False, True):
                panel.setStyleSheet(self.stylesheet(light))
                panel.set_light_theme(light)
                self.app.processEvents()
                panel.clear()
                panel.append_info("before hiding")
                before = panel.info_box.size()
                icon = panel.visibility_btn.icon().pixmap(18, 18).toImage()
                QTest.mouseClick(panel.visibility_btn, Qt.LeftButton)
                self.assertTrue(panel.info_box.viewport().isHidden())
                self.assertEqual(panel.info_box.size(), before)
                self.assertTrue(panel.visibility_btn.isVisible())
                self.assertNotEqual(icon, panel.visibility_btn.icon().pixmap(18, 18).toImage())
                hidden = panel.info_box.grab().toImage()
                panel.append_info("message while hidden", "error")
                self.assertEqual(hidden, panel.info_box.grab().toImage())
                font = panel.info_box.font().pointSize()
                panel.zoom_in_btn.click()
                self.assertEqual(panel.info_box.font().pointSize(), font + 1)
                panel.zoom_out_btn.click()
                panel.resize(panel.width() + 20, panel.height())
                panel.set_light_theme(not light)
                self.app.processEvents()
                self.assertTrue(panel.info_box.viewport().isHidden())
                QTest.mouseClick(panel.visibility_btn, Qt.LeftButton)
                self.assertTrue(panel.info_box.viewport().isVisible())
                self.assertEqual(panel.info_box.toPlainText(), "before hiding\nmessage while hidden")
                self.assertLess(panel.zoom_in_btn.geometry().right(), panel.visibility_btn.x())
        finally:
            panel.close()
            panel.deleteLater()

    def test_header_inset_title_pixels_and_refresh_preserve_privacy(self):
        """两种实际表头验证新命中区、长标题像素隔离和字体主题刷新。"""
        for table_type in (CrackTargetTable, AccessPointTable):
            tree = table_type()
            header = tree.header() if isinstance(tree, CrackTargetTable) else tree.horizontalHeader()
            clicks = []
            header.eyeClicked.connect(clicks.append)
            tree.resize(1100, 250)
            tree.show()
            try:
                for light in (None, False, True):
                    if light is not None:
                        tree.setStyleSheet(self.stylesheet(light))
                        tree.set_light_theme(light)
                    for points in (10, 12.5, 15):
                        masks = tree.mask_state()
                        tree.setFont(QFont("Microsoft YaHei", 10))
                        font = tree.font()
                        font.setPointSizeF(points)
                        tree.setFont(font)
                        tree.resize(1100 if points == 10 else 1200, 250)
                        self.app.processEvents()
                        self.assertEqual(tree.mask_state(), masks)
                        for column in (2, 3):
                            section = header._section_rect(column)
                            rect = eye_rect(section)
                            self.assertEqual(section.right() - rect.right(), 11)
                            before = header.is_masked(column)
                            count = len(clicks)
                            QTest.mouseMove(header.viewport(), rect.center())
                            QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
                            self.assertEqual(clicks[count:], [column])
                            self.assertEqual(header.is_masked(column), not before)
                            painted = header.viewport().grab(rect).toImage()
                            header.set_eye_sections(())
                            empty = header.viewport().grab(rect).toImage()
                            header.set_eye_sections((2, 3))
                            pixels = [painted.pixelColor(x, y) for x in range(painted.width())
                                      for y in range(painted.height())
                                      if painted.pixel(x, y) != empty.pixel(x, y)]
                            self.assertGreater(len(pixels), 15, (table_type, light, points, column))
                            edge = QPoint(section.right() - 7, rect.center().y())
                            self.assertFalse(rect.contains(edge))
                            QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, edge)
                            QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, section.center())
                            self.assertEqual(len(clicks), count + 1)
                            if isinstance(tree, CrackTargetTable):
                                self.assertEqual(tree._sort_column, -1)
                            else:
                                self.assertEqual(header.sortIndicatorSection(), -1)
                            tree.set_light_theme(bool(light))
                            header.viewport().update()
                            self.assertEqual(header.is_masked(column), not before)
                        # 长标题仅改变文字区域，不能进入图标及其左侧留白。
                        column = 2
                        title = tree.model().headerData(column, Qt.Horizontal)
                        tree.model().setHeaderData(column, Qt.Horizontal, "Long_filename_" * 30)
                        rect = eye_rect(header._section_rect(column)).adjusted(-3, 0, 0, 0)
                        titled = header.viewport().grab(rect).toImage()
                        section_image = header.viewport().grab(header._section_rect(column)).toImage()
                        tree.model().setHeaderData(column, Qt.Horizontal, "")
                        self.assertEqual(titled, header.viewport().grab(rect).toImage())
                        self.assertNotEqual(section_image, header.viewport().grab(header._section_rect(column)).toImage())
                        tree.model().setHeaderData(column, Qt.Horizontal, title)
            finally:
                tree.close()
                tree.deleteLater()
                self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_hidden_state_is_temporary_and_standard_panels_unchanged(self):
        first = InfoPanel(floating_zoom_controls=True)
        first.set_content_hidden(True)
        second = InfoPanel(floating_zoom_controls=True)
        standard = InfoPanel()
        self.assertFalse(second._content_hidden)
        self.assertFalse(second.visibility_btn.isChecked())
        self.assertIsNone(standard.visibility_btn)
        for panel in (first, second, standard):
            panel.deleteLater()

    def test_column_privacy_preferences_restore_in_new_table(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        target = CrackTarget(hash_file="fixture", ssid="Example", bssid="02:11:22:33:44:55")
        first, rebuilt = CrackTargetTable(), CrackTargetTable()
        try:
            first.set_targets((target,))
            first.set_masked(True, True)
            with tempfile.TemporaryDirectory() as temporary:
                manager = CaptureSettingsManager(Path(temporary) / "settings.json")
                manager.save({"crack": first.mask_state()})
                saved = manager.load()["crack"]
            rebuilt.set_targets((target,))
            rebuilt.set_masked(saved["mask_bssid_column"], saved["mask_ssid_column"])
            for column in (2, 3):
                self.assertTrue(rebuilt.header().is_masked(column))
                self.assertEqual(rebuilt.topLevelItem(0).text(column), first.topLevelItem(0).text(column))
            self.assertNotEqual(rebuilt.topLevelItem(0).text(2), target.ssid)
        finally:
            first.deleteLater()
            rebuilt.deleteLater()


if __name__ == "__main__":
    unittest.main()
