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

class RouterFirstEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=test_application()

    def test_lazy_tabs_preserve_settings_theme_identity_and_disposal(self):
        from modules.capture_services.capture_service import CaptureService
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from modules.ui_scale_manager import UiScaleManager
        service=CaptureService()
        with tempfile.TemporaryDirectory() as folder:
            manager=CaptureSettingsManager(Path(folder)/'capture.json')
            page=PacketCapturePage(service,settings_manager=manager,scale_manager=UiScaleManager(),light_theme=True)
            tabs=page.openwrt_tab
            self.assertEqual(tabs._created_pages,{})
            before=copy.deepcopy(page.settings['openwrt'])
            collected=tabs.collect_settings()
            for key in ('active_deauth','handshake_rounds','pmkid_duration_seconds'):
                self.assertEqual(collected.get(key),before.get(key))
            page.set_light_theme(False);self.assertEqual(tabs._created_pages,{})
            with patch('modules.main_pages.packet_capture.openwrt.router_files_page.RouterFilesPage.enter'),patch('modules.main_pages.packet_capture.openwrt.router_terminal_page.RouterTerminalPage.enter'):
                for index,name in ((2,'capture'),(3,'settings'),(1,'signal'),(4,'files'),(5,'terminal')):
                    tabs.tabs.setCurrentIndex(index);self.app.processEvents()
                    self.assertIn(name,tabs._created_pages)
                    self.assertIs(tabs.tabs.widget(index),tabs._created_pages[name])
                    created=tabs._created_pages[name]
                    tabs.tabs.setCurrentIndex(0);tabs.tabs.setCurrentIndex(index)
                    self.assertIs(tabs._created_pages[name],created)
                    self.assertEqual(tabs.tabs.count(),6)
                page.set_light_theme(True)
            page.dispose();page.deleteLater();service.deleteLater();self.app.processEvents()

    def test_dispose_without_opening_subpages_does_not_create_them(self):
        from modules.capture_services.capture_service import CaptureService
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        from modules.main_pages.packet_capture_page import PacketCapturePage
        with tempfile.TemporaryDirectory() as folder:
            service=CaptureService();page=PacketCapturePage(service,settings_manager=CaptureSettingsManager(Path(folder)/'capture.json'))
            page.dispose();self.assertEqual(page.openwrt_tab._created_pages,{})
            page.deleteLater();service.deleteLater();self.app.processEvents()
