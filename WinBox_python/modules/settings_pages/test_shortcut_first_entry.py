"""快捷命令二级设置页按需创建的真实窗口回归。"""

import unittest
from unittest.mock import patch

from modules.settings_pages import test_software_settings_autosave as fixtures
from modules.test_ui_scaling import test_application


class ShortcutFirstEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    setUp = fixtures.SoftwareSettingsAutosaveTests.setUp
    dispose = fixtures.SoftwareSettingsAutosaveTests.dispose

    def test_command_entry_does_not_build_file_grid_and_first_click_builds_once(self):
        window = self.window
        with patch("modules.settings_pages.shortcut_files_page.build_shortcut_files_page",
                   side_effect=AssertionError("file page built early")):
            window._select_category(6, animate=False)
            self.assertTrue(hasattr(window, "_command_items_grid"))
            self.assertFalse(hasattr(window, "_shortcut_files_grid"))
        window._shortcut_command_buttons[1].click()
        self.app.processEvents()
        grid = window._shortcut_files_grid
        self.assertEqual(window._shortcut_command_stack.currentIndex(), 1)
        window._shortcut_command_buttons[0].click()
        window._shortcut_command_buttons[1].click()
        self.assertIs(window._shortcut_files_grid, grid)
        self.assertFalse(window._user_changes.has_pending())

    def test_direct_navigation_and_reopen_preserve_file_page_without_config_writes(self):
        window = self.window
        window._select_category(6, animate=False)
        manager = window._shortcut_files_manager
        with patch.object(manager, "save", side_effect=AssertionError("unexpected write")):
            window._shortcut_command_stack.setCurrentIndex(1)
            self.app.processEvents()
            grid = window._shortcut_files_grid
            window.prepare_for_open()
            self.assertEqual(window._shortcut_command_stack.currentIndex(), 1)
            self.assertIs(window._shortcut_files_grid, grid)


if __name__ == "__main__":
    unittest.main()
