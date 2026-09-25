"""Window interaction regressions; all configuration lives in a temporary directory."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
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
