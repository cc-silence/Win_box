"""软件设置自动保存的真实窗口回归，配置全部隔离到临时目录。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import copy
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QLineEdit
from PySide6.QtGui import QKeySequence
from modules import settings_window as module


class SoftwareSettingsAutosaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name in ('ConfigManager', 'DownloadConfigManager', 'SoftwareItemsConfigManager',
                     'UpdateSettingsManager', 'ProxyConfigManager', 'QuickSettingsManager',
                     'CommandItemsManager', 'ShortcutFilesManager'):
            cls = getattr(module, name)
            manager = cls(root / (name + '.ini' if 'ConfigManager' == name or name == 'DownloadConfigManager' else name + '.json'))
            self.stack.enter_context(patch.object(module, name, return_value=manager))
        self.window = module.SettingsWindow()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.reject()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_three_pages_hide_footer_and_loading_never_saves(self):
        w = self.window
        with patch.object(w.config_manager, 'save') as save, patch.object(w.download_config_manager, 'save') as download:
            w._load_values(apply_appearance=False)
            save.assert_not_called()
            download.assert_not_called()
        for index in (0, 1, 2):
            w._select_category(index, animate=False)
            self.assertTrue(w.button_panel.isHidden())
        w._select_category(4, animate=False)
        self.assertFalse(w.button_panel.isHidden())

    def test_global_save_survives_reject_and_preserves_other_pending_domains(self):
        w = self.window
        baseline = copy.deepcopy(w._edit_snapshot['update_settings_config'])
        w.runtimeSettingsChanged.connect(runtime := Mock())
        w.auto_optimize_memory_enabled.setChecked(not w.auto_optimize_memory_enabled.isChecked())
        expected = str(w.auto_optimize_memory_enabled.isChecked()).lower()
        self.assertEqual(w.config_manager.load().get('runtime', 'auto_optimize_memory'), expected)
        runtime.assert_called_once()
        self.assertEqual(w._edit_snapshot['update_settings_config'], baseline)
        w.reject()
        w.prepare_for_open()
        self.assertEqual(str(w.auto_optimize_memory_enabled.isChecked()).lower(), expected)
        self.assertEqual(w.config_manager.load().get('runtime', 'auto_optimize_memory'), expected)

    def test_download_toggle_spin_and_unfocused_text_are_saved(self):
        w = self.window
        w._select_category(2, animate=False)
        notifications = Mock()
        w.downloadConfigChanged.connect(notifications)
        w.auto_download_after_check.setChecked(False)
        self.assertEqual(w.download_config_manager.load().get('download', 'auto_download_after_check'), 'false')
        w.max_concurrent_downloads.setValue(5)
        self.assertEqual(w.download_config_manager.load().getint('aria2', 'max_concurrent_downloads'), 5)
        w.rpc_host.setText('localhost')
        w.rpc_host.textEdited.emit('localhost')
        w.reject()
        self.assertEqual(w.download_config_manager.load().get('aria2_rpc', 'host'), 'localhost')
        self.assertEqual(w.download_config_manager.load().getint('aria2', 'max_concurrent_downloads'), 5)
        self.assertGreaterEqual(notifications.call_count, 3)

    def test_proxy_validation_retains_last_valid_configuration(self):
        w = self.window
        w._select_category(1, animate=False)
        edits = w.pages.widget(1).findChildren(QLineEdit)
        edits[0].setText('localhost')
        edits[1].setText('1081')
        edits[1].editingFinished.emit()
        self.assertEqual(module.ProxyConfigManager().get_http_url(), 'http://localhost:1081')
        saved = w.proxy_config_manager.path.read_bytes()
        edits[1].setText('0')
        edits[1].editingFinished.emit()
        self.assertEqual(w.proxy_config_manager.path.read_bytes(), saved)
        self.assertTrue(w.autosave_status_label.text())
        edits[1].setText('1082')
        edits[1].editingFinished.emit()
        self.assertFalse(w.autosave_status_label.text())
        w.reject()
        self.assertEqual(w.proxy_config_manager.get_http_url(), 'http://localhost:1082')

    def test_global_save_preserves_external_table_width(self):
        w = self.window
        config = w.config_manager.load()
        config.add_section('software_download_table')
        config.set('software_download_table', 'column_0', '251')
        w.config_manager.save(config)
        w.launcher_resident_enabled.setChecked(not w.launcher_resident_enabled.isChecked())
        self.assertEqual(w.config_manager.load().get('software_download_table', 'column_0'), '251')

    def test_background_secret_and_hotkey_are_not_overwritten(self):
        w = self.window
        w._select_category(2, animate=False)
        download = w.download_config_manager.load()
        download['aria2_rpc']['secret'] = 'generated-while-open'
        w.download_config_manager.save(download)
        global_config = w.config_manager.load()
        global_config['launcher']['hotkey'] = 'Ctrl+Alt+J'
        w.config_manager.save(global_config)
        for state in (False, True):
            w.auto_download_after_check.setChecked(state)
            w.auto_optimize_memory_enabled.setChecked(state)
            self.assertEqual(w.download_config_manager.load().get('aria2_rpc', 'secret'), 'generated-while-open')
            self.assertEqual(w.config_manager.load().get('launcher', 'hotkey'), 'Ctrl+Alt+J')

    def test_font_scale_and_hotkey_remain_saved_after_close(self):
        w = self.window
        w.ui_scale_combo.setCurrentIndex(w.ui_scale_combo.findData(125))
        w.ui_font_combo.setCurrentIndex(w.ui_font_combo.findData('bold'))
        w.launcher_hotkey_edit.setKeySequence(QKeySequence('Ctrl+Alt+K'))
        w.launcher_hotkey_edit.editingFinished.emit()
        w.reject()
        self.assertEqual(w.config_manager.load().get('ui', 'scale'), '125')
        self.assertEqual(w.config_manager.load().get('ui', 'font'), 'bold')
        self.assertEqual(w.config_manager.load().get('launcher', 'hotkey'), 'Ctrl+Alt+K')

    def test_software_settings_import_is_committed_without_confirm_button(self):
        w = self.window
        config = copy.deepcopy(w.config)
        config['ui']['host_mode'] = 'true'
        config['runtime']['auto_optimize_memory'] = 'false'
        config.add_section('software_download_table')
        config.set('software_download_table', 'column_0', '287')
        download = copy.deepcopy(w.download_config)
        download['aria2']['max_concurrent_downloads'] = '6'
        download.add_section('imported_extra')
        download.set('imported_extra', 'value', 'retained')
        result = {'settings_config': config, 'download_config': download,
                  'proxy_config': {'http_host': 'localhost', 'http_port': '1090'}}
        with patch.object(w.software_settings_share_io, 'import_settings', return_value=(True, result)):
            w._import_software_settings()
        self.assertEqual(w.config_manager.load().get('ui', 'host_mode'), 'true')
        self.assertEqual(w.config_manager.load().get('software_download_table', 'column_0'), '287')
        self.assertEqual(w.download_config_manager.load().getint('aria2', 'max_concurrent_downloads'), 6)
        self.assertEqual(w.download_config_manager.load().get('imported_extra', 'value'), 'retained')
        w.reject()
        self.assertEqual(w.proxy_config_manager.get_http_url(), 'http://localhost:1090')
        self.assertEqual(w.download_config_manager.load().getint('aria2', 'max_concurrent_downloads'), 6)

    def test_write_failure_is_visible_and_can_be_retried(self):
        w = self.window
        with patch.object(w.config_manager, 'save', side_effect=OSError('disk unavailable')):
            w.auto_optimize_memory_enabled.setChecked(not w.auto_optimize_memory_enabled.isChecked())
        self.assertIn('disk unavailable', w.autosave_status_label.text())
        w._software_autosave.flush()
        self.assertFalse(w.autosave_status_label.text())
        self.assertEqual(w.config_manager.load().getboolean('runtime', 'auto_optimize_memory'), w.auto_optimize_memory_enabled.isChecked())


if __name__ == '__main__':
    unittest.main()
