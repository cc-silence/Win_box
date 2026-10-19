"""Close-button task guard: mocked services, no real downloads or capture."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMainWindow
from main import MainWindow
from modules.desktop_shell.close_task_guard import confirm_task_close
from modules.desktop_shell.resident_runtime import ResidentRuntime

APP = QApplication.instance() or QApplication([])


class Window(MainWindow):
    """Minimal window using the production close handler without starting services."""
    def __init__(self):
        QMainWindow.__init__(self)
        self._runtime_disposing = False
        self.runtime = SimpleNamespace(
            _exiting=False, idle_blockers=Mock(return_value=[]),
            request_hide_main_window=Mock(), exit_application=Mock())
        self._close_button_action = Mock(return_value="exit")
        self._save_close_button_action = Mock()
        self._stop_window_control_hotkeys = Mock()


class CloseTaskGuardTests(unittest.TestCase):
    def setUp(self):
        self.window = Window()

    def tearDown(self):
        self.window.deleteLater()
        APP.processEvents()

    def prompt(self, choice, check=None):
        def run(dialog):
            if check:
                check(dialog)
            if choice == "tray":
                dialog.yes_button.click()
            elif choice == "exit":
                dialog.no_button.click()
            else:
                dialog.reject()
            return dialog.result()
        return patch("modules.desktop_shell.close_task_guard.ConfirmDialog.exec", run)

    def test_no_tasks_exits_without_prompt(self):
        with patch("modules.desktop_shell.close_task_guard.ConfirmDialog") as dialog:
            self.window.closeEvent(QCloseEvent())
        dialog.assert_not_called()
        self.window.runtime.exit_application.assert_called_once()
        self.window._stop_window_control_hotkeys.assert_called_once()
        self.window._save_close_button_action.assert_not_called()

    def test_tray_setting_keeps_existing_behavior_without_prompt(self):
        self.window._close_button_action.return_value = "tray"
        self.window.runtime.idle_blockers.return_value = ["download"]
        with patch("modules.desktop_shell.close_task_guard.ConfirmDialog") as dialog:
            self.window.closeEvent(QCloseEvent())
        dialog.assert_not_called()
        self.window.runtime.idle_blockers.assert_not_called()
        self.window.runtime.request_hide_main_window.assert_called_once_with(self.window)
        self.window.runtime.exit_application.assert_not_called()

    def test_each_activity_type_prompts_before_exit(self):
        for label in (
            "\u4e0b\u8f7d\u4efb\u52a1 2 \u4e2a",
            "\u8f6f\u4ef6\u66f4\u65b0\u4efb\u52a1\u4ecd\u5728\u8fd0\u884c",
            "\u6293\u5305\u4efb\u52a1\u6216\u73af\u5883\u68c0\u6d4b\u4ecd\u5728\u8fd0\u884c",
            "\u4e0b\u8f7d\u7b49\u5f85\u961f\u5217\u4ecd\u6709\u4efb\u52a1",
        ):
            with self.subTest(label=label):
                self.window.runtime.idle_blockers.return_value = [label]
                self.window.runtime.exit_application.reset_mock()
                with self.prompt("exit"):
                    event = QCloseEvent()
                    self.window.closeEvent(event)
                self.assertFalse(event.isAccepted())
                self.window.runtime.exit_application.assert_called_once()
                self.window.runtime.request_hide_main_window.assert_not_called()
                self.window._save_close_button_action.assert_not_called()

    def test_tray_choice_does_not_stop_services_or_change_setting(self):
        self.window.runtime.idle_blockers.return_value = ["download", "update", "capture"]
        with self.prompt("tray"):
            self.window.closeEvent(QCloseEvent())
        self.window.runtime.request_hide_main_window.assert_called_once_with(self.window)
        self.window.runtime.exit_application.assert_not_called()
        self.window._stop_window_control_hotkeys.assert_not_called()
        self.window._save_close_button_action.assert_not_called()

    def test_dismiss_prompt_cancels_window_close(self):
        self.window.runtime.idle_blockers.return_value = ["capture"]
        with self.prompt(None):
            event = QCloseEvent()
            self.window.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.window.runtime.request_hide_main_window.assert_not_called()
        self.window.runtime.exit_application.assert_not_called()
        self.assertFalse(self.window._close_task_prompt_open)

    def test_reentrant_close_does_not_show_second_prompt(self):
        self.window.runtime.idle_blockers.return_value = ["download"]
        count = []
        def nested(dialog):
            count.append(True)
            self.window.closeEvent(QCloseEvent())
            self.window.runtime.exit_application.assert_not_called()
        with self.prompt("tray", nested):
            self.window.closeEvent(QCloseEvent())
        self.assertEqual(count, [True])
        self.window.runtime.request_hide_main_window.assert_called_once()

    def test_prompt_lists_all_tasks_and_only_two_action_buttons(self):
        labels = ["download 3", "update", "capture", "download 3"]
        self.window.runtime.idle_blockers.return_value = labels
        def check(dialog):
            from PySide6.QtWidgets import QTextEdit
            text = dialog.findChild(QTextEdit).toPlainText()
            for label in set(labels):
                self.assertEqual(text.count(label), 1)
            self.assertEqual(dialog.yes_button.text(), "\u6700\u5c0f\u5316\u5230\u6258\u76d8")
            self.assertEqual(dialog.no_button.text(), "\u5173\u95ed\u8f6f\u4ef6")
            self.assertTrue(dialog.yes_button.isDefault())
            self.window.runtime.exit_application.assert_not_called()
        with self.prompt("tray", check):
            self.assertEqual(confirm_task_close(self.window, "exit"), "tray")

    def test_disposal_and_already_exiting_do_not_prompt(self):
        self.window.runtime.idle_blockers.return_value = ["capture"]
        self.window.runtime._exiting = True
        with patch("modules.desktop_shell.close_task_guard.ConfirmDialog") as dialog:
            self.assertEqual(confirm_task_close(self.window, "exit"), "exit")
        dialog.assert_not_called()
        self.window._runtime_disposing = True
        with patch("modules.desktop_shell.close_task_guard.ConfirmDialog") as dialog:
            self.window.closeEvent(QCloseEvent())
        dialog.assert_not_called()

    def test_actual_runtime_snapshot_ignores_paused_downloads_and_includes_work(self):
        runtime = SimpleNamespace(
            _log_export_service=None, cache_maintenance=SimpleNamespace(active=False),
            _download_service=SimpleNamespace(main_window_blocking_tasks=[], is_starting=False),
            _version_checker=None, _startup_firewall_controller=SimpleNamespace(active=False),
            _capture_service=None, main_window=None, _features=[])
        self.assertEqual(ResidentRuntime.idle_blockers(runtime), [])
        runtime._download_service.main_window_blocking_tasks = [object(), object()]
        runtime._capture_service = SimpleNamespace(is_busy=True, router_terminal=SimpleNamespace(active=False))
        runtime.main_window = SimpleNamespace(memory_cleanup_blockers=lambda: ["update"])
        labels = ResidentRuntime.idle_blockers(runtime)
        self.assertEqual(len(labels), 3)
        self.assertTrue(any("2" in text for text in labels))
        self.assertIn("update", labels)

    def test_prompt_failure_releases_reentry_flag(self):
        self.window.runtime.idle_blockers.return_value = ["capture"]
        with patch("modules.desktop_shell.close_task_guard.ConfirmDialog", side_effect=RuntimeError("fixture")):
            with self.assertRaises(RuntimeError):
                confirm_task_close(self.window, "exit")
        self.assertFalse(self.window._close_task_prompt_open)
        self.window.runtime.exit_application.assert_not_called()


if __name__ == "__main__":
    unittest.main()
