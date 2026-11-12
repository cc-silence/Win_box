import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QDialog
from modules.config_manager import ConfigManager
from modules.config_services.quick_settings_manager import QuickSettingsItem, QuickSettingsManager, icon_size_layout
from modules.dialog_theme import build_base_stylesheet
from modules.quick_settings import quick_settings_confirmation_dialog as confirmation
from modules.quick_settings import quick_settings_main_page as main_page
from modules.settings_pages import quick_settings_page as edit_page
from modules.settings_pages.quick_settings_confirmation_editor import QuickSettingsConfirmationEditor


class ConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
        if font_path.exists():
            QFontDatabase.addApplicationFont(str(font_path))
            cls.app.setFont(QFont("Microsoft YaHei", 10))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = ConfigManager(Path(self.temp.name) / 'settings.ini')
        theme = patch('modules.common_widgets.common_dialogs.build_current_base_stylesheet', side_effect=lambda config, scale_manager=None: build_base_stylesheet(self.config, False, 'dark', scale_manager))
        theme.start()
        self.addCleanup(theme.stop)

    def item(self, required=True, message='Line one\n\u64cd\u4f5c\u524d\u8bf7\u4e86\u89e3\u5f71\u54cd'):
        return QuickSettingsItem('Probe', 'bat', '{APP_DIR}/user_scripts/setting/probe.bat', confirmation_required=required, confirmation_message=message)

    def test_storage_legacy_separator_and_import(self):
        old = QuickSettingsItem.from_dict({'name':'Old', 'target_type':'bat', 'target_path':'old.bat'})
        self.assertFalse(old.confirmation_required)
        manager = QuickSettingsManager(Path(self.temp.name) / 'quick.json')
        item = self.item()
        manager.add_item(item)
        loaded = manager.get_items()[0]
        self.assertEqual(loaded.confirmation_message, item.confirmation_message)
        self.assertTrue(loaded.confirmation_required)
        loaded.confirmation_required = False
        manager.update_item(loaded)
        self.assertFalse(manager.get_items()[0].confirmation_required)
        self.assertEqual(manager.get_items()[0].confirmation_message, item.confirmation_message)
        merged, _ = manager.merge_imported_items(manager.load(), [item.to_dict()])
        self.assertTrue(QuickSettingsItem.from_dict(merged['items'][0]).confirmation_required)
        separator = QuickSettingsItem('', 'separator', '', entry_type='separator', confirmation_required=True, confirmation_message='Ignored')
        self.assertFalse(separator.confirmation_required)
        self.assertEqual(separator.confirmation_message, '')

    def test_editor_visibility_save_and_cancel(self):
        item = self.item()
        with patch.object(edit_page.QuickSettingsResourceService, 'prepare_icon_path', return_value=''), patch.object(edit_page.QuickSettingsResourceService, 'prepare_target_path', return_value=item.target_path), patch.object(edit_page.QuickSettingsResourceService, 'prepare_working_dir', return_value=''):
            dialog = edit_page.QuickSettingsEditDialog(item=item)
            self.addCleanup(dialog.deleteLater)
            self.assertTrue(dialog.confirmation_check.isChecked())
            self.assertFalse(dialog.confirmation_edit_button.isHidden())
            dialog.confirmation_check.setChecked(False)
            self.assertTrue(dialog.confirmation_edit_button.isHidden())
            dialog.confirmation_check.setChecked(True)
            output = []
            dialog.saved.connect(output.append)
            dialog._on_ok()
            self.assertEqual(len(output), 1)
            restored = QuickSettingsItem.from_dict(output[0].to_dict())
            self.assertTrue(restored.confirmation_required)
            self.assertEqual(restored.confirmation_message, item.confirmation_message)
            with patch.object(edit_page, 'QuickSettingsConfirmationEditor') as factory:
                child = factory.return_value
                child.Accepted = QDialog.Accepted
                child.exec.return_value = QDialog.Rejected
                child.message.return_value = 'Cancelled edit'
                dialog._edit_confirmation_message()
                self.assertEqual(dialog.confirmation_message, item.confirmation_message)
                child.exec.return_value = QDialog.Accepted
                child.message.return_value = 'New details'
                dialog._edit_confirmation_message()
                self.assertEqual(dialog.confirmation_message, 'New details')
            dialog.confirmation_message = ' \n '
            with patch.object(edit_page, 'MessageDialog') as message:
                dialog._on_ok()
                message.assert_called_once()
            self.assertEqual(len(output), 1)
            self.assertNotEqual(item.confirmation_message, dialog.confirmation_message)

    def test_text_editor_validation(self):
        dialog = QuickSettingsConfirmationEditor()
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.ok_button.isEnabled())
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.Rejected)
        dialog.message_edit.setPlainText('\u786e\u8ba4\u4fe1\u606f\nSecond line')
        self.assertTrue(dialog.ok_button.isEnabled())
        dialog.ok_button.click()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(dialog.message(), '\u786e\u8ba4\u4fe1\u606f\nSecond line')

    def test_acknowledgement_mouse_enter_and_render(self):
        for light in (False, True):
            with patch('modules.common_widgets.common_dialogs.build_current_base_stylesheet', side_effect=lambda config, scale_manager=None: build_base_stylesheet(self.config, light, 'light' if light else 'dark', scale_manager)):
                dialog = confirmation.QuickSettingsConfirmationDialog('Probe', 'Details\n\u8bf7\u786e\u8ba4\u5f71\u54cd')
            self.addCleanup(dialog.deleteLater)
            accepted = []
            dialog.accepted.connect(lambda: accepted.append(True))
            dialog.show()
            self.app.processEvents()
            self.assertFalse(dialog.yes_button.isEnabled())
            dialog.yes_button.click()
            QTest.keyClick(dialog, Qt.Key_Return)
            dialog.accept()
            self.assertEqual(accepted, [])
            self.assertTrue(dialog.isVisible())
            unchecked = dialog.acknowledge_check.grab().toImage()
            dialog.acknowledge_check.click()
            self.app.processEvents()
            self.assertTrue(dialog.yes_button.isEnabled())
            checked = dialog.acknowledge_check.grab().toImage()
            self.assertFalse(unchecked == checked)
            dialog.acknowledge_check.click()
            self.assertFalse(dialog.yes_button.isEnabled())
            dialog.acknowledge_check.click()
            QTest.keyClick(dialog, Qt.Key_Return)
            self.assertEqual(accepted, [True])
            again = confirmation.QuickSettingsConfirmationDialog('Probe', 'Details')
            self.assertFalse(again.acknowledge_check.isChecked())
            again.deleteLater()

    def test_actual_click_cancel_reentry_then_launch(self):
        button = main_page.QuickSettingsButton(self.item(), icon_size_layout(64))
        self.addCleanup(button.deleteLater)
        with patch.object(main_page.QuickSettingsExecutor, 'run', return_value=(True, '')) as run:
            def cancel():
                dialog = QApplication.activeModalWidget()
                self.assertIsInstance(dialog, confirmation.QuickSettingsConfirmationDialog)
                button._run_target()
                run.assert_not_called()
                dialog.close()
            QTimer.singleShot(0, cancel)
            button._run_target()
            run.assert_not_called()
            self.assertFalse(button._launch_pending)
            def accept():
                dialog = QApplication.activeModalWidget()
                self.assertFalse(dialog.yes_button.isEnabled())
                run.assert_not_called()
                dialog.acknowledge_check.click()
                dialog.yes_button.click()
            QTimer.singleShot(0, accept)
            button._run_target()
            run.assert_called_once_with(button.item)
            button.item.confirmation_required = False
            button._run_target()
            self.assertEqual(run.call_count, 2)
            button.item.confirmation_required = True
            button.item.confirmation_message = ''
            with patch.object(confirmation, 'MessageDialog') as message:
                button._run_target()
                message.assert_called_once()
            self.assertEqual(run.call_count, 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
