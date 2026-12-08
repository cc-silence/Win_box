"""快捷启动的隔离生命周期验证；所有命令和文件打开入口均为替身。"""

import configparser
import os
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPropertyAnimation, QThread, Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from modules.config_services.command_items_manager import CommandItem
from modules.config_services.shortcut_files_manager import ShortcutFileGroup, ShortcutFileItem
from modules.quick_launcher import quick_launcher_dialog as launcher
from modules.ui_scale_manager import UiScaleManager


class LauncherLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory(
            prefix="launcher-lifetime-", dir=r"C:\Users\CC\AppData\Local\Temp\opencode"))
        self.directory = Path(directory)
        self.target = self.directory / "probe.txt"
        self.target.write_text("not executed", encoding="utf-8")
        self.command = CommandItem("Probe command", "cmd", "not-executed", item_id="command")
        self.item = ShortcutFileItem("Probe file", "file", str(self.target), item_id="file")
        self.group = ShortcutFileGroup("Probe group", [self.item.id], "group")
        self.commands = Mock()
        self.commands.get_items.return_value = [self.command]
        self.files = Mock()
        self.files.load.return_value = {"root_order": [self.group.id]}
        self.files.get_items.return_value = {self.item.id: self.item}
        self.files.get_groups.return_value = {self.group.id: self.group}
        self.stack.enter_context(patch.object(launcher, "CommandItemsManager", return_value=self.commands))
        self.stack.enter_context(patch.object(launcher, "ShortcutFilesManager", return_value=self.files))
        provider = self.stack.enter_context(patch.object(launcher, "FileIconProvider"))
        provider.return_value.icon_for_path.return_value = QIcon()
        self.run = self.stack.enter_context(patch.object(launcher.CommandExecutor, "run", return_value=(True, "")))
        self.open = self.stack.enter_context(patch.object(launcher.ShortcutFileExecutor, "open_item", return_value=(True, "")))
        config = configparser.ConfigParser()
        config.read_dict({"ui": {"scale": "100", "font": "default"}, "launcher": {}})
        self.runtime = SimpleNamespace(config_manager=SimpleNamespace(load=lambda: config), main_window=None)
        self.dialog = launcher.QuickLauncherDialog(self.runtime)
        self.addCleanup(self.dispose)

    def flush_deletes(self):
        for _ in range(2):
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def dispose(self):
        if isValid(self.dialog):
            self.dialog.close_for_application_exit()
            self.dialog.deleteLater()
        self.flush_deletes()

    def open_group(self, connected=False):
        self.dialog.current_view = "files"
        self.dialog._refresh_view()
        if connected:
            self.dialog._open_file_group(self.group.id)
        else:
            with patch.object(launcher.ShortcutFileGroupDialog, "show_with_connected_transition"):
                self.dialog._open_file_group(self.group.id)
        return self.dialog._group_dialog

    def test_fade_reuses_one_animation_and_cancel_stops_it(self):
        for _ in range(20):
            self.dialog.show()
            self.dialog._fade_out()
            animation = self.dialog._fade_animation
            animation.setCurrentTime(animation.duration())
            self.assertFalse(self.dialog.isVisible())
        animations = [animation for animation in self.dialog.findChildren(QPropertyAnimation)
                      if animation.targetObject() is self.dialog]
        self.assertEqual(animations, [animation])
        self.dialog.show()
        self.dialog._fade_out()
        self.dialog.hide()
        self.assertFalse(self.dialog._fading_out)
        self.assertEqual(animation.state(), QPropertyAnimation.Stopped)

    def test_repeated_group_close_releases_all_children(self):
        for _ in range(20):
            group = self.open_group()
            self.dialog._close_group_dialog_immediately()
            self.flush_deletes()
            self.assertFalse(isValid(group))
            self.assertIsNone(self.dialog._group_dialog)
        self.assertEqual(self.dialog.findChildren(launcher.ShortcutFileGroupDialog), [])

    def test_replacement_and_escape_release_source_effect(self):
        with patch.object(launcher.QGuiApplication, "mouseButtons", return_value=Qt.LeftButton):
            old = self.open_group(connected=True)
        source = old._source_tile
        self.assertFalse(source.isEnabled())
        self.assertTrue(old._waiting_for_release)
        replacement = self.open_group()
        self.assertIsNot(old, replacement)
        self.assertTrue(source.isEnabled())
        self.assertIsNone(source.graphicsEffect())
        self.assertIs(self.dialog._group_dialog, replacement)
        QTest.keyClick(replacement, Qt.Key_Escape)
        self.flush_deletes()
        self.assertFalse(isValid(old))
        self.assertFalse(isValid(replacement))
        self.assertIsNone(self.dialog._group_dialog)

    def test_release_event_expands_once_and_close_cancels_cooldown(self):
        with patch.object(launcher.QGuiApplication, "mouseButtons", return_value=Qt.LeftButton):
            group = self.open_group(connected=True)
        self.assertTrue(group._waiting_for_release)
        with patch.object(group, "_start_pop_out", wraps=group._start_pop_out) as expand:
            QTest.mouseRelease(self.dialog, Qt.LeftButton)
            group._release_source_press()
            expand.assert_called_once()
        self.assertFalse(group._waiting_for_release)
        animation = group._transition_overlays[-1]._geometry_animation
        animation.setCurrentTime(animation.duration())
        self.assertTrue(group._settle_timer.isActive())
        source = group._source_tile
        group.close_immediately()
        self.assertFalse(group._settle_timer.isActive())
        self.assertTrue(source.isEnabled())
        self.assertEqual(group._transition_overlays, [])
        self.flush_deletes()
        self.assertFalse(isValid(group))

    def test_parent_destruction_releases_toplevel_overlays(self):
        with patch.object(launcher.QGuiApplication, "mouseButtons", return_value=Qt.LeftButton):
            group = self.open_group(connected=True)
        overlays = list(group._transition_overlays)
        self.assertTrue(overlays)
        self.dialog.deleteLater()
        self.flush_deletes()
        self.assertFalse(isValid(group))
        self.assertTrue(all(not isValid(overlay) for overlay in overlays))

    def test_real_tile_press_release_drives_group_without_polling(self):
        self.dialog.current_view = "files"
        self.dialog._refresh_view()
        self.dialog.show()
        self.app.processEvents()
        source = self.dialog.grid.tile_for_id(self.group.id)
        QTest.mousePress(source, Qt.LeftButton)
        group = self.dialog._group_dialog
        self.assertIsNotNone(group)
        QTest.mouseRelease(source, Qt.LeftButton)
        self.assertFalse(group._waiting_for_release)
        self.assertTrue(hasattr(group._transition_overlays[-1], "_geometry_animation"))

    def test_group_selection_emits_once_after_dialog_finishes(self):
        group = self.open_group()
        group._choose_item(self.item.id)
        self.open.assert_called_once_with(self.item)
        self.run.assert_not_called()
        self.assertIsNone(self.dialog._group_dialog)
        self.flush_deletes()
        self.assertFalse(isValid(group))

    def test_preview_reads_only_first_four_valid_members(self):
        items = {str(index): ShortcutFileItem(str(index), "file", str(self.target), item_id=str(index))
                 for index in range(1000)}
        self.dialog.file_items = items
        self.group.item_ids = ["missing"] + list(items)
        with patch.object(self.dialog, "_file_icon", return_value=QIcon()) as icon:
            nodes = self.dialog._file_nodes("")
        self.assertEqual([call.args[0].id for call in icon.call_args_list], ["0", "1", "2", "3"])
        self.assertEqual(len(nodes[0]["preview_icons"]), 4)
        self.assertIn("1001", nodes[0]["tooltip"])

    def test_switch_view_refreshes_once_and_preserves_signal_blocking(self):
        self.dialog.search_edit.setText("Probe")
        with patch.object(self.dialog.grid, "set_nodes") as refresh:
            self.dialog._switch_view(1)
            refresh.assert_called_once()
        self.assertEqual(self.dialog.search_edit.text(), "")
        self.dialog.search_edit.blockSignals(True)
        self.dialog._switch_view(0)
        self.assertTrue(self.dialog.search_edit.signalsBlocked())

    def test_context_and_error_dialogs_are_released(self):
        with patch.object(launcher, "QMenu") as factory:
            factory.return_value.exec.return_value = None
            self.dialog._show_item_context_menu(self.command.id, QPoint())
            factory.return_value.deleteLater.assert_called_once()
        self.run.return_value = (False, "Probe failure")
        self.open.return_value = (False, "Probe failure")
        with patch.object(launcher, "MessageDialog") as factory:
            self.dialog._activate_command_item(self.command)
            self.dialog._activate_file_item(self.item.id)
            self.assertEqual(factory.return_value.deleteLater.call_count, 2)

    def test_themes_scale_empty_missing_and_repeated_refresh(self):
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        self.runtime.main_window = owner
        for level in (100, 150, 175, 100):
            owner.scale_manager = UiScaleManager(level)
            for theme in ("light.qss", "dark.qss"):
                self.dialog.apply_theme(theme)
                self.dialog.resize(owner.scale_manager.px(760), owner.scale_manager.px(480))
                self.dialog.show()
                self.app.processEvents()
                self.assertEqual(self.dialog.main_button.width(), owner.scale_manager.px(44))
                self.assertFalse(self.dialog.grab().isNull())
                for _ in range(3):
                    self.dialog.reload_items()
                self.dialog.hide()
        self.target.unlink()
        self.dialog.current_view = "files"
        self.dialog.current_group_id = self.group.id
        self.assertTrue(self.dialog._file_nodes("")[0]["disabled"])
        self.files.get_items.return_value = {}
        self.files.get_groups.return_value = {}
        self.files.load.return_value = {"root_order": []}
        self.commands.get_items.return_value = []
        self.dialog.reload_items()
        self.assertEqual(self.dialog.current_group_id, "")
        self.assertEqual(self.dialog.grid._nodes, [])
        self.run.assert_not_called()
        self.open.assert_not_called()

    def test_dispose_leaves_independent_runtime_work_running(self):
        release = threading.Event()
        started = threading.Event()

        class ProbeWorker(QThread):
            def run(self):
                started.set()
                release.wait(5)

        worker = ProbeWorker()
        self.runtime.worker = worker
        worker.start()
        try:
            self.assertTrue(started.wait(1))
            self.dispose()
            self.assertTrue(worker.isRunning())
        finally:
            release.set()
            self.assertTrue(worker.wait(1000))


if __name__ == "__main__":
    unittest.main(verbosity=2)
