"""启动几何定向回归：使用模拟屏幕和离屏窗口，不启动 WinBox 后台服务。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from types import SimpleNamespace
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QApplication, QMainWindow
from .initial_window_geometry import initial_window_geometry, apply_initial_window_geometry


class InitialGeometryTests(unittest.TestCase):
    """尺寸比例、工作区约束与窗口生命周期检查。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_reference_and_larger_screens(self):
        for width, height, expected in (
            (1920, 1080, (1280, 720)),
            (2560, 1440, (1707, 960)),
            (2880, 1800, (1920, 1200)),
            (3840, 2160, (2560, 1440)),
        ):
            screen = QRect(0, 0, width, height)
            available = QRect(0, 0, width, height - 40)
            result = initial_window_geometry(screen, available, QSize(960, 600))
            self.assertEqual(result.size(), QSize(*expected))
            self.assertTrue(available.contains(result))
            self.assertLessEqual(abs(result.center().x() - available.center().x()), 1)
            self.assertLessEqual(abs(result.center().y() - available.center().y()), 1)

    def test_system_dpi_is_not_multiplied_again(self):
        # 4K + Windows 200% 的逻辑屏幕为 1920×1080，物理窗口对应 2560×1440。
        result = initial_window_geometry(QRect(0, 0, 1920, 1080),
                                         QRect(0, 0, 1920, 1040), QSize(960, 600))
        self.assertEqual(result.size(), QSize(1280, 720))

    def test_small_work_area_and_layout_minimum(self):
        for screen, available, minimum, expected in (
            (QRect(0, 0, 1280, 720), QRect(0, 0, 1280, 680), QSize(960, 600), QSize(960, 600)),
            (QRect(0, 0, 800, 600), QRect(0, 0, 800, 560), QSize(960, 600), QSize(800, 560)),
            (QRect(0, 0, 1920, 1080), QRect(0, 0, 1920, 1040), QSize(1400, 800), QSize(1400, 800)),
        ):
            result = initial_window_geometry(screen, available, minimum)
            self.assertEqual(result.size(), expected)
            self.assertTrue(available.contains(result))

    def test_secondary_screen_and_side_taskbar(self):
        screen = QRect(-2560, -400, 2560, 1440)
        available = QRect(-2480, -400, 2480, 1440)
        result = initial_window_geometry(screen, available, QSize(960, 600))
        self.assertTrue(available.contains(result))
        self.assertLessEqual(abs(result.center().x() - available.center().x()), 1)
        self.assertLessEqual(abs(result.center().y() - available.center().y()), 1)

    def test_manual_resize_hide_and_maximize_restore(self):
        class Window(QMainWindow):
            def screen(self):
                return SimpleNamespace(geometry=lambda: QRect(0, 0, 1920, 1080),
                                       availableGeometry=lambda: QRect(0, 0, 1920, 1040))
        window = Window()
        window.setWindowFlags(Qt.FramelessWindowHint)
        window.setMinimumSize(960, 600)
        apply_initial_window_geometry(window)
        self.assertEqual(window.size(), QSize(1280, 720))
        window.show()
        self.app.processEvents()
        window.resize(1100, 680)
        window.hide()
        window.show()
        self.app.processEvents()
        self.assertEqual(window.size(), QSize(1100, 680))
        window.showMaximized()
        self.app.processEvents()
        window.showNormal()
        self.app.processEvents()
        self.assertEqual(window.size(), QSize(1100, 680))
        window.close()
        window.deleteLater()


if __name__ == "__main__":
    unittest.main()
