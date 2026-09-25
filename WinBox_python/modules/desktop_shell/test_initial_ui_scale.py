"""首启选档回归；只读写临时目录，不改用户配置或屏幕设置。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect
from modules.config_manager import ConfigManager
from modules.config_services.config_store import ConfigPair
from .initial_ui_scale import initial_ui_scale, recommended_ui_scale


def screen(width, height, available_height=None):
    return SimpleNamespace(
        geometry=lambda: QRect(0, 0, width, height),
        availableGeometry=lambda: QRect(0, 0, width, available_height or height - 40),
    )


class InitialScaleTests(unittest.TestCase):
    def test_recommendations_use_logical_size_and_available_space(self):
        for width, height, expected in (
            (1920, 1080, 100), (2560, 1440, 125), (2880, 1800, 150),
            (3840, 2160, 175), (3440, 1440, 125), (1080, 1920, 100),
            (1280, 720, 100),
        ):
            self.assertEqual(recommended_ui_scale(screen(width, height)), expected)
        # 4K + 200% 的逻辑尺寸仍是 1920×1080，不能再次乘 DPI。
        self.assertEqual(recommended_ui_scale(screen(1920, 1080)), 100)
        self.assertEqual(recommended_ui_scale(screen(3840, 2160, 700)), 100)

    def test_first_choice_persists_and_screen_changes_do_not_replace_it(self):
        with TemporaryDirectory() as folder:
            manager = ConfigManager(Path(folder) / "settings.ini")
            self.assertFalse(manager.has_saved_ui_scale())
            self.assertEqual(initial_ui_scale(manager, screen(2560, 1440)), 125)
            self.assertTrue(manager.has_saved_ui_scale())
            with patch.object(manager, "save", wraps=manager.save) as save:
                self.assertEqual(initial_ui_scale(manager, screen(3840, 2160)), 125)
                save.assert_not_called()

    def test_manual_standard_and_legacy_scales_are_preserved(self):
        with TemporaryDirectory() as folder:
            manager = ConfigManager(Path(folder) / "settings.ini")
            for stored, expected in ((100, 100), (150, 150), (96, 100)):
                config = manager.load()
                config.set("ui", "scale", str(stored))
                manager.save(config)
                with patch.object(manager, "save", wraps=manager.save) as save:
                    self.assertEqual(initial_ui_scale(manager, screen(3840, 2160)), expected)
                    save.assert_not_called()
                self.assertEqual(manager.load().getint("ui", "scale"), stored)

    def test_release_mirror_does_not_count_as_user_preference(self):
        with TemporaryDirectory() as folder:
            primary = Path(folder) / "user" / "settings.ini"
            mirror = Path(folder) / "package" / "settings.ini"
            seed = ConfigManager(mirror)
            config = seed.load()
            config.set("ui", "scale", "175")
            seed.save(config)
            manager = ConfigManager(mirror)
            manager._pair = ConfigPair(primary, mirror)
            self.assertFalse(manager.has_saved_ui_scale())
            self.assertEqual(initial_ui_scale(manager, screen(1920, 1080)), 100)
            self.assertTrue(primary.is_file())
            self.assertEqual(ConfigManager(primary).load().getint("ui", "scale"), 100)
            self.assertEqual(initial_ui_scale(manager, screen(3840, 2160)), 100)

    def test_smoke_check_does_not_write_and_write_error_is_reported(self):
        with TemporaryDirectory() as folder:
            manager = ConfigManager(Path(folder) / "settings.ini")
            self.assertEqual(initial_ui_scale(manager, screen(2560, 1440), persist=False), 125)
            self.assertFalse(manager.path.exists())
            with patch.object(manager, "save", side_effect=PermissionError("read only")):
                with self.assertLogs("modules.desktop_shell.initial_ui_scale", level="WARNING") as logs:
                    self.assertEqual(initial_ui_scale(manager, screen(2560, 1440)), 125)
                self.assertIn("read only", logs.output[0])
            self.assertFalse(manager.path.exists())


if __name__ == "__main__":
    unittest.main()
