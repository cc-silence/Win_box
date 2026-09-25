"""Window interaction regressions; all configuration lives in a temporary directory."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QFontDatabase, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSplitter
import test_independence as fixture
from modules.desktop_shell.application_identity import APP_DISPLAY_NAME, WINDOW_TITLE
from modules.desktop_shell.tray_controller import TrayController


def mouse(widget, kind, position, held=True):
    local = widget.mapFromGlobal(position)
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    event = QMouseEvent(kind, QPointF(local), QPointF(position), button,
                        Qt.LeftButton if held else Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(widget, event)


class WindowChromeTests(unittest.TestCase):
    setUpClass = classmethod(fixture.IndependenceTests.setUpClass.__func__)
    setUp = fixture.IndependenceTests.setUp
    tearDown = fixture.IndependenceTests.tearDown

    def test_state_icons_grips_and_title_double_click(self):
        window = self.window
        normal_icon = window.maximize_button.icon().pixmap(32, 32).toImage()
        window.showMaximized()
        self.app.processEvents()
        self.assertTrue(window.maximize_button.property("iconPath").endswith("icon_restore.png"))
        self.assertNotEqual(window.maximize_button.icon().pixmap(32, 32).toImage(), normal_icon)
        self.assertTrue(all(grip.isHidden() for grip in (*window._all_grips(), window.size_grip)))
        window.light_theme = not window.light_theme
        window.apply_appearance()
        self.assertTrue(window.maximize_button.property("iconPath").endswith("icon_restore.png"))
        QTest.mouseDClick(window.title_label, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(window.isMaximized())
        self.assertTrue(window.maximize_button.property("iconPath").endswith("icon_maximize.png"))
        self.assertTrue(all(not grip.isHidden() for grip in (*window._all_grips(), window.size_grip)))
        window.maximize_button.click()
        self.assertTrue(window.isMaximized())
        window.maximize_button.click()
        self.assertFalse(window.isMaximized())

    def test_drag_restore_and_corner_resize(self):
        window = self.window
        window.resize(1100, 700)
        self.app.processEvents()
        normal_size = window.size()
        window.showMaximized()
        self.app.processEvents()
        title = window.title_bar
        start = title.mapToGlobal(QPoint(350, title.height() // 2))
        with patch.object(window.window_chrome, "_start_system_move", return_value=False):
            mouse(title, QEvent.MouseButtonPress, start)
            self.assertTrue(window.isMaximized())
            mouse(title, QEvent.MouseMove, start + QPoint(1, 1))
            self.assertTrue(window.isMaximized())
            end = start + QPoint(80, 60)
            mouse(title, QEvent.MouseMove, end)
            self.app.processEvents()
            self.assertFalse(window.isMaximized())
            self.assertEqual(window.size(), normal_size)
            self.assertTrue(all(not grip.isHidden() for grip in window._all_grips()))
            mouse(title, QEvent.MouseButtonRelease, end, False)
        self.assertIsNone(window.window_chrome._press)
        grip = window.bottom_right_grip
        start = grip.mapToGlobal(grip.rect().center())
        old_size = window.size()
        mouse(grip, QEvent.MouseButtonPress, start)
        mouse(grip, QEvent.MouseMove, start + QPoint(40, 30))
        mouse(grip, QEvent.MouseButtonRelease, start + QPoint(40, 30), False)
        self.assertGreater(window.width(), old_size.width())
        self.assertGreater(window.height(), old_size.height())

    def test_native_move_is_requested_after_restore(self):
        window = self.window
        window.showMaximized()
        self.app.processEvents()
        title = window.title_label
        start = title.mapToGlobal(title.rect().center())
        restored = []
        def native():
            restored.append(not window.isMaximized())
            return True
        with patch.object(window.window_chrome, "_start_system_move", side_effect=native) as move:
            mouse(title, QEvent.MouseButtonPress, start)
            mouse(title, QEvent.MouseMove, start + QPoint(80, 60))
            move.assert_called_once()
        self.assertEqual(restored, [True])
        self.assertIsNone(window.window_chrome._press)

    def test_maximized_has_no_transparent_outer_margin(self):
        window = self.window
        for scale in (100, 175):
            window.set_appearance(scale, "default", "ask")
            for light in (True, False):
                window.light_theme = light
                window.apply_appearance()
                window.showMaximized()
                self.app.processEvents()
                self.assertEqual(window.root_layout.getContentsMargins(), (0, 0, 0, 0))
                self.assertEqual(window.window_frame.geometry(), window.rect())
                image = window.grab().toImage()
                self.assertEqual(image.pixelColor(0, 0).alpha(), 255)
                self.assertEqual(image.pixelColor(image.width()-1, image.height()-1).alpha(), 255)
                window.showNormal()
                self.app.processEvents()
                self.assertEqual(window.root_layout.getContentsMargins(), (round(10*scale/100),)*4)
                self.assertFalse(window.window_frame.property("windowExpanded"))

    def test_scale_updates_all_hit_regions_without_window_resize(self):
        window = self.window
        monitor = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 4096, 2160))
        screen_patch = patch.object(window, "screen", return_value=monitor)
        screen_patch.start()
        self.addCleanup(screen_patch.stop)
        for light in (True, False):
            window.light_theme = light
            for level in (100, 125, 150, 175, 100):
                window.set_appearance(level, "default", "ask")
                expected = window.scale_manager.px(16)
                # No event wait and no explicit resize to repair stale grip geometry.
                self.assertEqual(window.top_left_grip.width(), expected)
                self.assertEqual(window.left_grip.width(), expected)
                self.assertEqual(window.top_grip.height(), expected)
                image = window.grab().toImage()
                dpr = image.devicePixelRatio()
                for grip in window._all_grips():
                    rect = grip.geometry().intersected(window.window_frame.geometry())
                    self.assertFalse(rect.isEmpty(), (level, grip.corner))
                    alpha = max(image.pixelColor(round(x*dpr), round(y*dpr)).alpha()
                                for x in range(rect.left(), rect.right()+1)
                                for y in range(rect.top(), rect.bottom()+1)
                                if x == rect.left() or x == rect.right()
                                or y == rect.top() or y == rect.bottom())
                    self.assertGreater(alpha, 0, (level, grip.corner))
                    point = grip.geometry().center()
                    if "left" in grip.corner:
                        point.setX(grip.geometry().right()-1)
                    if "right" in grip.corner:
                        point.setX(grip.geometry().left()+1)
                    if "top" in grip.corner:
                        point.setY(grip.geometry().bottom()-1)
                    if "bottom" in grip.corner:
                        point.setY(grip.geometry().top()+1)
                    self.assertIs(window.childAt(point), grip)

    def test_title_icons_render_at_each_requested_size(self):
        for level in (100, 125, 150, 175):
            self.window.set_appearance(level, "default", "ask")
            for button in (self.window.minimize_button, self.window.maximize_button,
                           self.window.theme_button, self.window.close_btn):
                size = QSize(self.window.scale_manager.px(20), self.window.scale_manager.px(20))
                self.assertEqual(button.iconSize(), size)
                self.assertEqual(button.icon().pixmap(size).size(), size)

    def test_relocated_bundle_icons_stay_vector_but_custom_images_do_not(self):
        import shutil
        from modules import icon_utils
        destination = self.root / "portable/images"
        (destination / "icons").mkdir(parents=True)
        name = "icon_maximize.png"
        shutil.copy2(icon_utils.IMAGES_DIR / "icons" / name, destination / "icons" / name)
        custom = self.root / name
        shutil.copy2(destination / "icons" / name, custom)
        try:
            with patch.object(icon_utils, "__file__", str(self.root / "portable/resources/modules/icon_utils.py")), \
                 patch.object(icon_utils, "IMAGES_DIR", destination):
                icon_utils.clear_icon_cache()
                for light in (True, False):
                    icon = icon_utils.get_theme_icon(str(destination / "icons" / name), light)
                    self.assertEqual(icon.pixmap(35, 35).size(), QSize(35, 35))
                self.assertIsNone(icon_utils._small_vector_icon(str(custom), None))
        finally:
            icon_utils.clear_icon_cache()

    def test_scale_resizes_normal_window_and_maximizes_when_needed(self):
        window = self.window
        monitor = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 1920, 1040))
        with patch.object(window, "screen", return_value=monitor):
            window.set_appearance(100, "default", "ask")
            window.showNormal()
            window.setGeometry(100, 80, 1000, 650)
            window.set_appearance(125, "default", "ask")
            self.assertFalse(window.isMaximized())
            self.assertEqual(window.size(), QSize(1250, 812))
            same = window.geometry()
            window.set_appearance(125, "Microsoft YaHei", "tray")
            self.assertEqual(window.geometry(), same)
            window.set_appearance(175, "default", "ask")
            self.assertTrue(window.isMaximized())
            window.set_appearance(100, "default", "ask")
            self.assertTrue(window.isMaximized())

    def test_display_branding_without_storage_rename(self):
        self.assertEqual(self.window.windowTitle(), APP_DISPLAY_NAME)
        self.assertEqual(self.window.title_label.text(), WINDOW_TITLE)
        with patch("modules.desktop_shell.tray_controller.QSystemTrayIcon") as tray_type:
            tray_type.isSystemTrayAvailable.return_value = True
            tray = TrayController(self.window.windowIcon(), lambda: None, lambda: None, self.app)
            tray_type.return_value.setToolTip.assert_called_once_with(APP_DISPLAY_NAME)
            self.assertTrue(all(APP_DISPLAY_NAME in a.text() for a in tray.menu.actions()))
            tray.close()
        self.assertTrue(fixture.SingleInstanceController._build_server_name().startswith("CrackTool."))

    def test_splitter_handles_transparent_but_draggable(self):
        window = self.window
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
        tabs = window.page.crack_tab
        for key in ("settings", "tools"):
            tabs.tabs.setCurrentIndex(tabs.TAB_KEYS.index(key))
            self.app.processEvents()
        output = Path("build/ui-review")
        output.mkdir(parents=True, exist_ok=True)
        for light in (False, True):
            window.light_theme = light
            for scale in (100, 175):
                window.set_appearance(scale, "default", "ask")
                window.resize(2200, 1400)
                for key in ("settings", "tools"):
                    tabs.tabs.setCurrentIndex(tabs.TAB_KEYS.index(key))
                    self.app.processEvents()
                    page = tabs._pages[key]
                    splitters = page.findChildren(QSplitter)
                    self.assertTrue(splitters)
                    image = window.grab().toImage()
                    for splitter in splitters:
                        handle = splitter.handle(1)
                        self.assertTrue(handle.isVisible())
                        self.assertEqual(splitter.handleWidth(), 5)
                        self.assertTrue(handle.isEnabled())
                        point = handle.mapTo(window, handle.rect().center())
                        if not light:
                            color = image.pixelColor(point)
                            self.assertLess(max(color.red(), color.green(), color.blue()), 100, color.name())
                        old = splitter.sizes()
                        low, high = splitter.getRange(1)
                        desired = min(high, old[0] + 20)
                        if desired == old[0]:
                            desired = max(low, old[0] - 20)
                        self.assertNotEqual(desired, old[0], (low, high, old))
                        splitter.moveSplitter(desired, 1)
                        self.app.processEvents()
                        self.assertNotEqual(splitter.sizes(), old)
                    if scale == 100:
                        window.grab().save(str(output / f"hidden-splitters-{key}-{light}.png"))


if __name__ == "__main__":
    unittest.main()
