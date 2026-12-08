"""使用真实模态控件验证设置页临时窗口；保存回调隔离，不执行系统操作。"""

import ast
import inspect
import os
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QMenu, QPushButton, QWidget
from shiboken6 import isValid

from modules import settings_window as settings
from modules.settings_pages import command_items_page as commands
from modules.settings_pages import folder_dialogs as folders
from modules.settings_pages import quick_settings_page as quick
from modules.settings_pages import script_help_dialog as help_page
from modules.settings_pages import shortcut_files_page as files
from modules.settings_pages import software_items_page as software
from modules.settings_pages import update_notes_dialog as notes
from modules.test_ui_scaling import test_application


class SettingsTemporaryDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def setUp(self):
        self.owner = QWidget()
        self.created = []
        self.children = []

    def flush(self):
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def tearDown(self):
        self.owner.deleteLater()
        self.flush()

    def dialog_factory(self, dialog_class, accepted, prepare=lambda dialog: None, action=None):
        """仅安排一次按钮操作，保留真实 exec、结果读取和控件销毁过程。"""
        def create(*args, **kwargs):
            dialog = dialog_class(*args, **kwargs)
            prepare(dialog)
            self.assertFalse(dialog.testAttribute(Qt.WA_DeleteOnClose))
            self.created.append(dialog)

            def choose():
                self.children.extend(dialog.findChildren(QWidget))
                if action is not None:
                    action(dialog)
                    return
                button = next((button for button in dialog.findChildren(QPushButton)
                               if button.property("dialogAcceptButton")), None)
                button = button or getattr(dialog, "ok_button", None)
                if accepted:
                    (button.click if button else dialog.accept)()
                else:
                    dialog.reject()
            QTimer.singleShot(0, choose)
            return dialog
        return create

    def assert_released(self):
        self.flush()
        self.assertTrue(all(not isValid(widget) for widget in self.created + self.children))

    def test_editors_confirm_cancel_and_reopen_preserve_saved_signals(self):
        command = commands.CommandItem("Before", "cmd", "echo fixture", item_id="command")
        command_separator = commands.CommandItem("Group", "separator", "", entry_type="separator", item_id="command-group")
        script = quick.QuickSettingsItem("Before", "bat", "{APP_DIR}/user_scripts/fixture.bat", item_id="script")
        script_separator = quick.QuickSettingsItem("Group", "separator", "", entry_type="separator", item_id="script-group")
        file_item = files.ShortcutFileItem("Before", "file", __file__, item_id="file")
        self.owner._command_items_manager = Mock()
        self.owner._quick_settings_manager = Mock()
        self.owner._shortcut_files_manager = Mock()
        self.owner._command_items_manager.get_items.return_value = [command, command_separator]
        self.owner._quick_settings_manager.get_items.return_value = [script, script_separator]
        self.owner._shortcut_files_manager.get_items.return_value = {file_item.id: file_item}
        cases = (
            (commands, "CommandItemDialog", "_add_command_item", (), "_on_command_item_added", False),
            (commands, "CommandItemDialog", "_edit_command_item", (command.id,), "_update_command_item", False),
            (commands, "QuickSettingsSeparatorDialog", "_add_command_separator", (), "_on_command_separator_added", True),
            (commands, "QuickSettingsSeparatorDialog", "_edit_command_item", (command_separator.id,), "_update_command_separator", True),
            (quick, "QuickSettingsEditDialog", "_add_quick_settings_item", (), "_on_item_added", False),
            (quick, "QuickSettingsEditDialog", "_edit_quick_settings_item", (script.id,), "_on_item_updated", False),
            (quick, "QuickSettingsSeparatorDialog", "_add_quick_settings_separator", (), "_on_separator_added", True),
            (quick, "QuickSettingsSeparatorDialog", "_edit_quick_settings_item", (script_separator.id,), "_on_separator_updated", True),
            (files, "ShortcutFileDialog", "_edit_item", (file_item.id,), "_save_item", False),
        )

        def prepare(dialog):
            dialog.name_edit.setText("Edited")
            if hasattr(dialog, "command_edit"):
                dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData("cmd"))
                dialog.command_edit.setPlainText("echo fixture")
            if hasattr(dialog, "type_combo"):
                dialog.target_edit.setText("fixture.bat")
                dialog.icon_edit.clear()

        with patch.object(quick, "_restore_parent_window"), \
                patch.object(quick.QuickSettingsResourceService, "prepare_target_path", return_value=script.target_path):
            for page, name, entry, args, callback, separator in cases:
                dialog_class = getattr(page, name)
                for accepted in (False, True, False, True):
                    with self.subTest(page=page.__name__, entry=entry, separator=separator, accepted=accepted):
                        with patch.object(page, name, Accepted=QDialog.Accepted,
                                          side_effect=self.dialog_factory(dialog_class, accepted, prepare)), \
                                patch.object(page, callback) as saved:
                            getattr(page, entry)(self.owner, *args)
                        self.assertEqual(saved.call_count, int(accepted))
                        if accepted:
                            payload = saved.call_args.args[-1] if separator else saved.call_args.args[1]
                            self.assertEqual(payload if separator else payload.name, "Edited")
                        self.assert_released()
                        self.assertEqual(self.owner.findChildren(QDialog), [])

    def test_folder_rename_reads_result_before_release_and_cancel_keeps_name(self):
        owner = SimpleNamespace(
            software_items_dirty=False,
            software_items_manager=SimpleNamespace(resolve_path=folders.resolve_portable_path),
        )
        tree = software.SoftwareItemsTree(owner, self.owner)
        tree.load_items([{"type": "folder", "id": "folder", "name": "Before", "children": []}])
        item = tree.topLevelItem(0)
        real_dialog = software.FolderEditDialog
        for index, accepted in enumerate((False, True, False, True)):
            previous = item.text(0)
            owner.software_items_dirty = False
            name = f"Renamed {index}"
            with patch.object(software, "FolderEditDialog", Accepted=QDialog.Accepted, side_effect=self.dialog_factory(
                real_dialog, accepted, lambda dialog: dialog.name_input.setText(name),
            )):
                tree.rename_folder(item)
            self.assertEqual(item.text(0), name if accepted else previous)
            self.assertEqual(owner.software_items_dirty, accepted)
            self.assert_released()

    def test_icon_and_confirmation_editors_keep_cancelled_drafts_and_release_children(self):
        folder = folders.FolderEditDialog(parent=self.owner)
        script = quick.QuickSettingsEditDialog(self.owner)
        script.confirmation_message = "Before"
        cases = (
            (folders, "IconPickerDialog", folder._choose_icon, folder, "icon_path",
             lambda dialog: setattr(dialog, "selected_icon", "fixture.svg"), "fixture.svg"),
            (quick, "QuickSettingsConfirmationEditor", script._edit_confirmation_message, script,
             "confirmation_message", lambda dialog: dialog.message_edit.setPlainText("Edited"), "Edited"),
        )
        for page, name, entry, owner, field, prepare, expected in cases:
            real_dialog = getattr(page, name)
            for accepted in (False, True, False, True):
                previous = getattr(owner, field)
                with patch.object(page, name, Accepted=QDialog.Accepted,
                                  side_effect=self.dialog_factory(real_dialog, accepted, prepare)):
                    entry()
                self.assertEqual(getattr(owner, field), expected if accepted else previous)
                self.assert_released()
                self.assertEqual(owner.findChildren(QDialog), [])

    def test_help_and_notes_reopen_release_browsers_and_close_connections(self):
        for page, entry in ((help_page, help_page.show_script_help_dialog), (notes, notes.show_update_notes_dialog)):
            real_dialog = page.FramelessDialog
            for accepted in (False, True) * 2:
                with patch.object(page, "FramelessDialog", side_effect=self.dialog_factory(real_dialog, accepted)):
                    entry(self.owner)
                self.assert_released()
                self.assertEqual(self.owner.findChildren(QDialog), [])

    def test_menus_dispatch_while_actions_are_alive_and_cancel_does_nothing(self):
        separator = SimpleNamespace(id="separator", name="Group", is_separator=True)
        group = SimpleNamespace(id="group", name="Group")
        self.owner._command_items_manager = Mock()
        self.owner._command_items_manager.get_items.return_value = [separator]
        self.owner._quick_settings_manager = Mock()
        self.owner._quick_settings_manager.get_items.return_value = [separator]
        self.owner._shortcut_files_manager = Mock()
        self.owner._shortcut_files_manager.get_groups.return_value = {group.id: group}
        self.owner._shortcut_files_open_group_id = ""
        self.owner._export_command_item = Mock()
        self.owner._export_quick_setting_item = Mock()
        cases = (
            (commands, commands._show_command_context_menu, separator.id, "_edit_command_item"),
            (quick, quick._show_quick_settings_context_menu, separator.id, "_edit_quick_settings_item"),
            (files, files._show_item_menu, "file", "_edit_item"),
            (files, files._show_group_menu, group.id, "_open_group"),
        )
        for page, entry, item_id, callback in cases:
            real_factory = page.create_themed_menu
            for select in (False, True, False, True):
                actions = []

                def create(parent, light):
                    menu = real_factory(parent, light)
                    self.created.append(menu)

                    def choose():
                        actions.extend(menu.actions())
                        if select:
                            menu.setActiveAction(menu.actions()[0])
                            QTest.keyClick(menu, Qt.Key_Return)
                        else:
                            menu.close()
                    QTimer.singleShot(0, choose)
                    return menu

                def dispatch(*args):
                    self.flush()
                    self.assertTrue(isValid(self.created[-1]))
                    self.assertTrue(all(isValid(action) for action in actions))

                with self.subTest(page=page.__name__, entry=entry.__name__, select=select):
                    with ExitStack() as stack:
                        stack.enter_context(patch.object(page, "create_themed_menu", side_effect=create))
                        called = stack.enter_context(patch.object(page, callback, side_effect=dispatch))
                        moved = stack.enter_context(patch.object(files, "_move_item"))
                        entry(self.owner, item_id, QPoint())
                    self.assertEqual(called.call_count, int(select))
                    moved.assert_not_called()
                    self.assert_released()
                    self.assertTrue(all(not isValid(action) for action in actions))
                    self.assertEqual(self.owner.findChildren(QMenu), [])
        self.owner._export_command_item.assert_not_called()
        self.owner._export_quick_setting_item.assert_not_called()

    def test_delete_confirmation_and_validation_errors_release_without_config_writes(self):
        item = SimpleNamespace(id="fixture", is_separator=False)
        self.owner._command_items_manager = Mock()
        self.owner._quick_settings_manager = Mock()
        for page, manager, entry, refresh in (
            (commands, self.owner._command_items_manager, commands._delete_command_item, "_load_command_items_data"),
            (quick, self.owner._quick_settings_manager, quick._delete_quick_settings_item, "_load_quick_settings_data"),
        ):
            manager.get_items.return_value = [item]
            real_dialog = page.ConfirmDialog
            for accepted in (False, True, False, True):
                manager.delete_item.reset_mock()
                with patch.object(page, "ConfirmDialog", Accepted=QDialog.Accepted,
                                  side_effect=self.dialog_factory(real_dialog, accepted)), \
                        patch.object(page, refresh) as reload:
                    entry(self.owner, item.id)
                self.assertEqual(manager.delete_item.call_count, int(accepted))
                self.assertEqual(reload.call_count, int(accepted))
                self.assert_released()

        editor = quick.QuickSettingsEditDialog(self.owner)
        real_message = quick.MessageDialog
        for _ in range(3):
            with patch.object(quick, "MessageDialog", side_effect=self.dialog_factory(real_message, True)):
                editor._on_ok()
            self.assert_released()
            self.assertTrue(isValid(editor))
            self.assertEqual(editor.findChildren(QDialog), [])

    def test_file_menus_keep_nested_confirmation_and_rename_results_alive(self):
        manager = Mock()
        group = SimpleNamespace(id="group", name="Before")
        manager.get_groups.return_value = {group.id: group}
        self.owner._shortcut_files_manager = manager
        self.owner._shortcut_files_open_group_id = ""
        real_menu = files.create_themed_menu
        cases = (
            (files._show_item_menu, "file", "ConfirmDialog", "delete_item"),
            (files._show_group_menu, group.id, "TextInputDialog", "rename_group"),
        )

        def create_menu(parent, light):
            menu = real_menu(parent, light)
            self.created.append(menu)

            def choose():
                self.children.extend(menu.actions())
                menu.setActiveAction(menu.actions()[1])
                QTest.keyClick(menu, Qt.Key_Return)
            QTimer.singleShot(0, choose)
            return menu

        def prepare(dialog):
            if hasattr(dialog, "text_input"):
                dialog.text_input.setText("Edited")

        for entry, item_id, name, operation in cases:
            dialog_class = getattr(files, name)
            for accepted in (False, True, False, True):
                getattr(manager, operation).reset_mock()
                with patch.object(files, "create_themed_menu", side_effect=create_menu), \
                        patch.object(files, name, Accepted=QDialog.Accepted,
                                     side_effect=self.dialog_factory(dialog_class, accepted, prepare)), \
                        patch.object(files, "_refresh_grid") as refresh:
                    entry(self.owner, item_id, QPoint())
                self.assertEqual(getattr(manager, operation).call_count, int(accepted))
                self.assertEqual(refresh.call_count, int(accepted))
                if accepted:
                    expected = (item_id, "Edited") if operation == "rename_group" else (item_id,)
                    self.assertEqual(getattr(manager, operation).call_args.args, expected)
                self.assert_released()
                self.assertEqual(self.owner.findChildren(QDialog), [])
                self.assertEqual(self.owner.findChildren(QMenu), [])

    def test_service_callbacks_preserve_boolean_results_visible_parent_and_cleanup(self):
        logical_parent = object()
        host = SimpleNamespace(_visible_dialog_parent=Mock(return_value=self.owner))
        for name, entry in (
            ("MessageDialog", settings.SettingsWindow._show_message_dialog),
            ("ConfirmDialog", settings.SettingsWindow._confirm_dialog),
        ):
            dialog_class = getattr(settings, name)
            for accepted in (False, True, False, True):
                host._visible_dialog_parent.reset_mock()
                with patch.object(settings, name, Accepted=QDialog.Accepted,
                                  side_effect=self.dialog_factory(dialog_class, accepted)):
                    result = entry(host, logical_parent, "Title", "Message")
                self.assertIs(result, accepted if name == "ConfirmDialog" else None)
                host._visible_dialog_parent.assert_called_once_with(logical_parent)
                self.assertIs(self.created[-1].parentWidget(), self.owner)
                self.assert_released()
                self.assertEqual(self.owner.findChildren(QDialog), [])

            dialog = dialog_class("Title", "Message", self.owner)
            self.created.append(dialog)
            self.children.extend(dialog.findChildren(QWidget))
            with patch.object(settings, name, return_value=dialog, Accepted=QDialog.Accepted), \
                    patch.object(dialog, "exec", side_effect=RuntimeError("fixture")):
                with self.assertRaisesRegex(RuntimeError, "fixture"):
                    entry(host, logical_parent, "Title", "Message")
            self.assert_released()

    def test_import_mode_merge_replace_cancel_close_and_exceptions_release_widgets(self):
        host = SimpleNamespace(_visible_dialog_parent=Mock(return_value=self.owner))
        dialog_class = folders.MessageDialog
        entry = settings.SettingsWindow._ask_shortcut_files_mode
        for choice, expected in (("合并", "merge"), ("替换", "replace"), ("取消", None), ("close", None)) * 2:
            def choose(dialog):
                if choice == "close":
                    dialog.close_btn.click()
                else:
                    next(button for button in dialog.findChildren(QPushButton)
                         if button.text() == choice).click()

            with self.subTest(choice=choice):
                with patch.object(folders, "MessageDialog", side_effect=self.dialog_factory(
                    dialog_class, False, action=choose,
                )):
                    result = entry(host, host)
                self.assertEqual(result, expected)
                host._visible_dialog_parent.assert_called_with(host)
                self.assert_released()
                self.assertEqual(self.owner.findChildren(QDialog), [])

        for stage in ("exec", "buttons"):
            dialog = dialog_class("Title", "Message", self.owner)
            self.created.append(dialog)

            def fail(*args, **kwargs):
                self.children.extend(dialog.findChildren(QWidget))
                raise RuntimeError("fixture")

            with self.subTest(stage=stage):
                with patch.object(folders, "MessageDialog", return_value=dialog), ExitStack() as stack:
                    if stage == "exec":
                        stack.enter_context(patch.object(dialog, "exec", side_effect=fail))
                    else:
                        stack.enter_context(patch.object(settings, "QPushButton", side_effect=fail))
                    with self.assertRaisesRegex(RuntimeError, "fixture"):
                        entry(host, host)
                self.assert_released()
                self.assertEqual(self.owner.findChildren(QDialog), [])

    def test_window_message_callers_share_entry_and_release_on_confirm_cancel_exception(self):
        source = ast.parse(inspect.getsource(settings.SettingsWindow))
        creators = {
            method.name for method in source.body[0].body if isinstance(method, ast.FunctionDef)
            for node in ast.walk(method) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name) and node.func.id == "MessageDialog"
        }
        self.assertEqual(creators, {"_show_message_dialog", "_ask_shortcut_files_mode"})
        callers = {
            method.name for method in source.body[0].body if isinstance(method, ast.FunctionDef)
            for node in ast.walk(method) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute) and node.func.attr == "_show_message_dialog"
        }
        self.assertTrue({
            "_import_quick_settings", "_import_quick_setting_item", "_import_shortcut_files",
            "_import_command_items", "_import_command_item", "_create_desktop_shortcut",
            "_on_startup_firewall_removal_finished", "show_software_script_in_explorer", "_accept_settings",
        }.issubset(callers))

        self.owner._visible_dialog_parent = Mock(return_value=self.owner)
        self.owner._show_message_dialog = Mock(wraps=MethodType(settings.SettingsWindow._show_message_dialog, self.owner))
        self.owner.remove_startup_firewall_rules_btn = QPushButton(self.owner)
        self.owner.software_items_manager = SimpleNamespace(
            resolve_path=lambda value: Path(__file__).with_name("fixture-missing-script.py"),
        )
        cases = (
            (settings.SettingsWindow._on_startup_firewall_removal_finished, (True, ["Line one", "Line two"])),
            (settings.SettingsWindow._on_startup_firewall_removal_finished, (False, [])),
            (settings.SettingsWindow.show_software_script_in_explorer, ({},)),
            (settings.SettingsWindow.show_software_script_in_explorer, ({"script": "missing"},)),
        )
        dialog_class = settings.MessageDialog
        with patch.object(settings.subprocess, "Popen", side_effect=AssertionError("no external process")), \
                patch.object(settings.QDesktopServices, "openUrl", side_effect=AssertionError("no external URL")):
            for entry, args in cases:
                for accepted in (False, True):
                    self.owner._show_message_dialog.reset_mock()
                    with patch.object(settings, "MessageDialog", side_effect=self.dialog_factory(dialog_class, accepted)):
                        self.assertIsNone(entry(self.owner, *args))
                    self.owner._show_message_dialog.assert_called_once()
                    self.assertIs(self.owner._show_message_dialog.call_args.args[0], self.owner)
                    self.assert_released()

            dialog = dialog_class("Title", "Message", self.owner)
            self.created.append(dialog)
            self.children.extend(dialog.findChildren(QWidget))
            with patch.object(settings, "MessageDialog", return_value=dialog), \
                    patch.object(dialog, "exec", side_effect=RuntimeError("fixture")):
                with self.assertRaisesRegex(RuntimeError, "fixture"):
                    cases[0][0](self.owner, *cases[0][1])
            self.assert_released()

    def test_firewall_confirmation_exits_scope_before_mock_thread_and_releases_on_exception(self):
        button = QPushButton(self.owner)
        worker = Mock()
        self.owner.remove_startup_firewall_rules_btn = button
        self.owner._remove_startup_firewall_rules_worker = worker
        dialog_class = settings.ConfirmDialog
        thread_instance = Mock()

        def thread_factory(**kwargs):
            self.assert_released()
            self.assertIs(kwargs["target"], worker)
            self.assertTrue(kwargs["daemon"])
            self.assertFalse(button.isEnabled())
            return thread_instance

        for accepted in (False, True, False, True):
            button.setEnabled(True)
            thread_instance.reset_mock()
            with patch.object(settings, "ConfirmDialog", Accepted=QDialog.Accepted,
                              side_effect=self.dialog_factory(dialog_class, accepted, action=lambda dialog:
                                  (dialog.yes_button if accepted else dialog.no_button).click())) as create, \
                    patch.object(settings.threading, "Thread", side_effect=thread_factory) as thread:
                settings.SettingsWindow._remove_startup_firewall_rules(self.owner)
            self.assertEqual(create.call_args.kwargs, {"yes_text": "删除规则", "no_text": "取消"})
            self.assertEqual(thread.call_count, int(accepted))
            self.assertEqual(thread_instance.start.call_count, int(accepted))
            self.assertEqual(button.isEnabled(), not accepted)
            self.assert_released()

        button.setEnabled(True)
        dialog = dialog_class("Title", "Message", self.owner)
        self.created.append(dialog)
        self.children.extend(dialog.findChildren(QWidget))
        with patch.object(settings, "ConfirmDialog", return_value=dialog, Accepted=QDialog.Accepted), \
                patch.object(dialog, "exec", side_effect=RuntimeError("fixture")), \
                patch.object(settings.threading, "Thread") as thread:
            with self.assertRaisesRegex(RuntimeError, "fixture"):
                settings.SettingsWindow._remove_startup_firewall_rules(self.owner)
        thread.assert_not_called()
        worker.assert_not_called()
        self.assertTrue(button.isEnabled())
        self.assert_released()


if __name__ == "__main__":
    unittest.main()
