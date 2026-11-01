"""首次进入页面的延迟构造、配置保存与释放验证。"""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from modules.test_ui_scaling import test_application
from modules.settings_pages import test_software_settings_autosave as fixtures

class SettingsFirstEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=test_application()
    setUp=fixtures.SoftwareSettingsAutosaveTests.setUp
    dispose=fixtures.SoftwareSettingsAutosaveTests.dispose

    def test_initial_view_does_not_build_unopened_forms(self):
        w=self.window
        self.assertFalse(hasattr(w,'use_aria2'))
        self.assertFalse(hasattr(w,'update_positions_list'))
        self.assertFalse(hasattr(w,'_proxy_save_fn'))
        before=copy.deepcopy(w.download_config)
        w._save_download_values(persist=False)
        self.assertEqual(w.download_config,before)
        w.prepare_for_open()
        self.assertFalse(hasattr(w,'use_aria2'))

    def test_download_form_loads_and_autosaves_after_navigation(self):
        w=self.window;w._select_category(2,animate=False)
        self.assertTrue(hasattr(w,'use_aria2'))
        w.max_concurrent_downloads.setValue(5)
        self.assertEqual(w.download_config_manager.load().getint('aria2','max_concurrent_downloads'),5)
        w.reject();w.prepare_for_open()
        self.assertEqual(w.max_concurrent_downloads.value(),5)

    def test_proxy_and_update_forms_connect_once(self):
        from PySide6.QtWidgets import QLineEdit
        w=self.window;w._select_category(1,animate=False)
        edits=w.pages.widget(1).findChildren(QLineEdit)
        edits[0].setText('localhost');edits[1].setText('1081');edits[1].editingFinished.emit()
        self.assertEqual(w.proxy_config_manager.get_http_url(),'http://localhost:1081')
        w._select_category(4,animate=False)
        self.assertTrue(hasattr(w,'update_positions_list'))
        page=w.pages.widget(4);w._select_category(0,animate=False);w._select_category(4,animate=False)
        self.assertIs(w.pages.widget(4),page)
        w._update_options_ctrl.save_values(persist=False)
