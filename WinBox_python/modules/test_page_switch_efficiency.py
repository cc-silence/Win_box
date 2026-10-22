"""页面重复切换的资源复用和系统位数探测验证。"""
import os
import unittest
from unittest.mock import patch,Mock
from PySide6.QtWidgets import QWidget,QVBoxLayout
from modules.test_ui_scaling import test_application
from modules.ui_scale_manager import UiScaleManager

class PageSwitchEfficiencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=test_application()

    def test_known_windows_architecture_does_not_run_platform_probe(self):
        from modules.platform_services.system_architecture import current_system_architecture
        current_system_architecture.cache_clear()
        try:
            for environment,expected in (({'PROCESSOR_ARCHITECTURE':'AMD64'},'x64'),({'PROCESSOR_ARCHITECTURE':'x86','PROCESSOR_ARCHITEW6432':'ARM64'},'arm64')):
                current_system_architecture.cache_clear()
                with patch.dict(os.environ,environment,clear=True),patch('modules.platform_services.system_architecture.platform.machine',side_effect=AssertionError('external probe called')):
                    self.assertEqual(current_system_architecture(),expected)
        finally:current_system_architecture.cache_clear()

    def test_unknown_environment_still_uses_platform_fallback(self):
        from modules.platform_services.system_architecture import current_system_architecture
        current_system_architecture.cache_clear()
        try:
            with patch.dict(os.environ,{},clear=True),patch('modules.platform_services.system_architecture.platform.machine',return_value='AMD64') as machine:
                self.assertEqual(current_system_architecture(),'x64')
                self.assertEqual(current_system_architecture(),'x64')
                machine.assert_called_once()
        finally:current_system_architecture.cache_clear()

    def test_grid_reflow_reuses_tiles_but_reload_rebuilds(self):
        from modules.quick_settings.quick_settings_main_page import QuickSettingsMainPage
        root=QWidget();layout=QVBoxLayout(root);UiScaleManager().publish(root)
        page=QuickSettingsMainPage(root,scale_manager=UiScaleManager());layout.addWidget(page)
        root.resize(1000,700);root.show();self.app.processEvents()
        original=[page.grid_layout.itemAt(i).widget() for i in range(page.grid_layout.count())]
        self.assertTrue(original)
        columns=page._rendered_layout_key[0]
        with patch.object(page,'_columns_for_size',return_value=columns+1),patch.object(page.manager,'get_items',side_effect=AssertionError('unnecessary configuration reload')):
            page._refresh_grid()
            self.assertEqual(original,[page.grid_layout.itemAt(i).widget() for i in range(page.grid_layout.count())])
            page.set_sidebar_resizing(True);page._refresh_grid();page.set_sidebar_resizing(False)
            self.assertEqual(original,[page.grid_layout.itemAt(i).widget() for i in range(page.grid_layout.count())])
        page.reload_items()
        self.assertIsNot(original[0],page.grid_layout.itemAt(0).widget())
        root.close();root.deleteLater()

    def test_table_batch_restores_painting_after_error(self):
        from modules.main_pages.software_download_page import SoftwareDownloadPage
        from types import SimpleNamespace
        table=Mock();table.updatesEnabled.return_value=True
        target=SimpleNamespace(table=table,_reload_item_rows=Mock(side_effect=ValueError('failure')))
        with self.assertRaises(ValueError):SoftwareDownloadPage.reload_items(target)
        self.assertEqual([call.args[0] for call in table.setUpdatesEnabled.call_args_list],[False,True])
