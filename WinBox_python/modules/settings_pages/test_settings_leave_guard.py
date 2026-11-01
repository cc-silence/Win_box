"""Isolated settings navigation regression; no live user configuration."""
from unittest.mock import Mock, patch
from modules.settings_pages.test_software_settings_autosave import SoftwareSettingsAutosaveTests
from modules.settings_pages import settings_leave_guard as guard_module

class UserSettingsLeaveTests(SoftwareSettingsAutosaveTests):
    def setUp(self):
        super().setUp()
        self.dialog=Mock()
        self.dialog.exec.return_value=guard_module.ConfirmDialog.Rejected
        self.dialog_class=self.stack.enter_context(patch.object(guard_module,"ConfirmDialog",return_value=self.dialog))
        self.dialog_class.Accepted=1
        self.dialog_class.Rejected=0

    def test_main_navigation_and_exit_use_same_guard(self):
        import main as main_module
        from types import SimpleNamespace
        from modules.desktop_shell.resident_runtime import ResidentRuntime
        from modules.settings_pages.settings_leave_guard import confirm_main_window_leave
        current=object();target=object()
        guard=SimpleNamespace(confirm=Mock(return_value=False))
        window=SimpleNamespace(settings_page=current,settings_window=SimpleNamespace(_user_changes=guard),
            _page_idle_key_for_widget=Mock(return_value="settings"),
            _page_idle_reclaimer=SimpleNamespace(activate=Mock(),deactivate=Mock()))
        widgets=SimpleNamespace(stackedWidget=SimpleNamespace(currentWidget=lambda:current))
        with patch.object(main_module,"widgets",widgets):
            self.assertFalse(main_module.MainWindow._prepare_page_switch(window,target))
            window._page_idle_key_for_widget.assert_not_called()
            guard.confirm.return_value=True
            self.assertTrue(main_module.MainWindow._prepare_page_switch(window,target))
        guard.confirm.return_value=False
        runtime=SimpleNamespace(_exiting=False,main_window=window)
        ResidentRuntime.exit_application(runtime)
        self.assertFalse(runtime._exiting)
        self.assertFalse(confirm_main_window_leave(window))

    def test_native_close_event_is_cancelled_with_pending_edits(self):
        from PySide6.QtGui import QCloseEvent
        w=self.window;w._select_category(4,animate=False)
        w.update_custom_ext_input.setPlainText(".abc")
        event=QCloseEvent()
        self.assertTrue(w._user_changes.eventFilter(w,event))
        self.assertFalse(event.isAccepted())
        self.assertTrue(w._user_changes.has_pending())

    def test_explicit_cancel_restores_tree_scale_and_clears_pending(self):
        w=self.window;w._select_category(3,animate=False)
        original=w.software_tree_scale_slider.value()
        w.software_tree_scale_slider.setValue(125 if original!=125 else 150)
        self.assertTrue(w._user_changes.has_pending())
        w.cancel_btn.click()
        self.assertEqual(w.software_tree_scale_slider.value(),original)
        self.assertFalse(w._user_changes.has_pending())

    def test_imported_software_data_is_detected_before_lazy_page_exists(self):
        w=self.window
        self.assertFalse(hasattr(w,"software_tree"))
        w.software_items_config["items"]=[{"id":"imported","type":"folder","name":"imported","children":[]}]
        self.assertTrue(w._user_changes.has_pending())
        w.cancel_btn.click()
        self.assertFalse(w._user_changes.has_pending())

    def test_cancel_navigation_keeps_page_and_edit(self):
        w=self.window;w._select_category(4,animate=False)
        w.update_custom_ext_input.setPlainText(".abc")
        w._select_category(0,animate=False)
        self.assertEqual(w._selected_category_index,4)
        self.assertEqual(w.update_custom_ext_input.toPlainText(),".abc")
        self.assertTrue(w.category_buttons[4].isChecked())
        self.assertFalse(w.category_buttons[0].isChecked())
        self.dialog_class.assert_called_once()

    def test_save_navigation_persists_before_switch_without_reject(self):
        w=self.window;w._select_category(4,animate=False)
        w.update_custom_ext_input.setPlainText(".abc")
        self.dialog.exec.return_value=self.dialog_class.Accepted
        rejected=Mock();w.rejected.connect(rejected)
        w._select_category(0,animate=False)
        self.assertEqual(w._selected_category_index,0)
        self.assertIn(".abc",w.update_settings_manager.load()["package_scan"]["custom_extensions"])
        self.assertFalse(w._user_changes.has_pending())
        rejected.assert_not_called()

    def test_reverting_edits_and_software_autosave_do_not_prompt(self):
        w=self.window;w._select_category(4,animate=False)
        original=w.update_custom_ext_input.toPlainText()
        w.update_custom_ext_input.setPlainText(".abc")
        w.update_custom_ext_input.setPlainText(original)
        w._select_category(0,animate=False)
        w.auto_optimize_memory_enabled.setChecked(not w.auto_optimize_memory_enabled.isChecked())
        w._select_category(4,animate=False)
        self.dialog_class.assert_not_called()

    def test_failed_save_blocks_navigation_and_preserves_edits(self):
        w=self.window;w._select_category(4,animate=False)
        w.update_custom_ext_input.setPlainText(".abc")
        self.dialog.exec.return_value=self.dialog_class.Accepted
        with patch.object(w,"_accept_settings",return_value=None):
            w._select_category(0,animate=False)
        self.assertEqual(w._selected_category_index,4)
        self.assertTrue(w._user_changes.has_pending())

    def test_quick_command_and_files_changes_all_participate(self):
        w=self.window
        for manager in (w._quick_settings_manager,w._command_items_manager,w._shortcut_files_manager):
            baseline=manager.load()
            changed=dict(baseline)
            changed["items"]=[{"id":"new","name":"fixture","target_type":"separator","entry_type":"separator"}]
            with patch.object(manager,"load",return_value=changed),patch.object(manager,"is_dirty",return_value=True):
                self.assertTrue(w._user_changes.has_pending())

    def test_title_close_cancel_keeps_edit_and_explicit_cancel_discards(self):
        w=self.window;w._select_category(4,animate=False)
        w.update_custom_ext_input.setPlainText(".abc")
        rejected=Mock();w.rejected.connect(rejected)
        w.close_btn.click()
        rejected.assert_not_called()
        self.assertTrue(w._user_changes.has_pending())
        w.cancel_btn.click()
        rejected.assert_called_once()
        self.assertFalse(w._user_changes.has_pending())

if __name__=="__main__":
    import unittest
    unittest.main()
