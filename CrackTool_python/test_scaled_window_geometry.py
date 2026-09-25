"""Pure geometry tests: logical pixels, monitor origin and bounded growth."""
import unittest
from PySide6.QtCore import QRect, QSize
from modules.desktop_shell.initial_window_geometry import scaled_window_geometry


class ScaledWindowGeometryTests(unittest.TestCase):
    def test_proportional_growth(self):
        rect, expanded = scaled_window_geometry(QRect(200, 100, 1280, 720), 100, 125,
                                                QRect(0, 0, 1920, 1040), QSize(960, 600))
        self.assertEqual(rect.size(), QSize(1600, 900))
        self.assertFalse(expanded)

    def test_overflow_in_either_dimension_maximizes(self):
        for area in (QRect(0, 0, 1500, 1200), QRect(0, 0, 1920, 850)):
            rect, expanded = scaled_window_geometry(QRect(0, 0, 1280, 720), 100, 125,
                                                    area, QSize(960, 600))
            self.assertTrue(expanded)
            self.assertTrue(area.contains(rect))

    def test_shrink_and_negative_monitor_origin(self):
        area = QRect(-1920, 0, 1920, 1040)
        rect, expanded = scaled_window_geometry(QRect(-1900, 50, 1600, 900), 125, 100,
                                                area, QSize(960, 600))
        self.assertEqual(rect.size(), QSize(1280, 720))
        self.assertTrue(area.contains(rect))
        self.assertFalse(expanded)

    def test_exact_fit_is_not_overflow(self):
        area = QRect(0, 0, 1600, 900)
        rect, expanded = scaled_window_geometry(QRect(0, 0, 1280, 720), 100, 125,
                                                area, QSize(960, 600))
        self.assertEqual(rect, area)
        self.assertFalse(expanded)


if __name__ == "__main__":
    unittest.main()
