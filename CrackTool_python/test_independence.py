"""独立应用的隔离、外观和生命周期回归；只使用临时配置。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, PropertyMock
from PySide6.QtWidgets import QApplication

from modules import config_manager
from modules.config_services import capture_settings_manager
from modules.crack_services.crack_service import CrackService
from modules.desktop_shell.crack_application import CrackWindow
from modules.desktop_shell.single_instance import SingleInstanceController
from modules.common_widgets.common_dialogs import MessageDialog


class IndependenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cracktool-regression-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"CRACKTOOL_USER_CONFIG_DIR": str(self.root / "user")})
        self.env.start()
        self.addCleanup(self.env.stop)
        for module, key, value in (
            (config_manager, "CONFIG_DIR", self.root / "mirror"),
            (config_manager, "SETTINGS_FILE", self.root / "mirror/settings.ini"),
            (capture_settings_manager, "CONFIG_DIR", self.root / "mirror"),
        ):
            mock = patch.object(module, key, value)
            mock.start()
            self.addCleanup(mock.stop)
        self.service = CrackService()
        self.window = CrackWindow(self.service, smoke=True)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.service.shutdown()
        if not self.window._exiting:
            self.window.page.dispose()
        self.window._exiting = True
        self.window.close()
        self.window.deleteLater()
        self.service.deleteLater()
        self.app.processEvents()

    def test_application_has_no_router_download_or_update_runtime(self):
        for name in ("modules.capture_services.capture_service", "modules.main_pages.software_download_page",
                     "modules.main_pages.software_update_page", "modules.desktop_shell.resident_runtime"):
            self.assertNotIn(name, sys.modules)
        self.assertTrue(SingleInstanceController._build_server_name().startswith("CrackTool."))
        self.assertEqual(self.window.page.crack_tab.tabs.count(), 5)
        self.assertFalse(hasattr(self.window.page, "openwrt_tab"))

    def test_removed_cleanup_group_leaves_task_controls_and_table_actions(self):
        from PySide6.QtWidgets import QGroupBox, QPushButton
        work = self.window.page.crack_tab.work_page
        tools = work.tools
        removed = {"reset_exhausted", "remove_cracked", "remove_exhausted"}
        for name in ("reset_button", "remove_cracked_button", "remove_exhausted_button"):
            self.assertFalse(hasattr(tools, name))
        self.assertFalse(removed.intersection(
            button.property("captureAction") for button in tools.findChildren(QPushButton)))
        groups = tools.findChildren(QGroupBox)
        self.assertEqual(len(groups), 4)
        layout = tools.layout()
        self.assertEqual(layout.indexOf(tools.rest_panel),
                         layout.indexOf(tools.preset_combo.parentWidget()) + 1)
        self.assertEqual(layout.indexOf(tools.after_combo.parentWidget()),
                         layout.indexOf(tools.rest_panel) + 1)
        for state in ("idle", "running", "paused", "stopping"):
            tools.set_state(state, paused=state == "paused", has_targets=True)
        tools.set_state("idle", has_targets=True)
        self.assertTrue(tools.import_button.isEnabled())
        self.assertTrue(tools.import_folder_button.isEnabled())
        self.assertIsNotNone(work.targets.retryRequested)
        self.assertIsNotNone(work.targets.clearFinishedRequested)

    def test_defaults_and_persistence_are_independent(self):
        manager = self.window.page.settings_manager
        settings = manager.load()
        self.assertEqual(set(settings), {"crack"})
        self.assertEqual(settings["crack"]["targets"] if "targets" in settings["crack"] else [], [])
        self.assertEqual(settings["crack"]["output_dir"], "{USER_DOWNLOADS}\\跑包")
        self.assertEqual(settings["crack"]["wordlist_tools"]["output_dir"], "{USER_DOWNLOADS}\\字典去重")
        settings["crack"]["compute_mode"] = "cpu"
        manager.save(settings)
        self.assertEqual(manager.load()["crack"]["compute_mode"], "cpu")
        for name in ("crack_settings.json", "crack_state.json"):
            self.assertTrue((self.root / "user/tasks" / name).is_file())
            self.assertTrue((self.root / "mirror/tasks" / name).is_file())
        self.assertFalse(list(self.root.rglob("openwrt*")))

    def test_all_pages_scale_and_theme_without_reconstruction(self):
        tabs = self.window.page.crack_tab
        for index in range(tabs.tabs.count()):
            tabs.tabs.setCurrentIndex(index)
            self.app.processEvents()
        pages = dict(tabs._pages)
        for light in (True, False):
            self.window.light_theme = light
            for scale in (100, 125, 150, 175):
                self.assertTrue(self.window.set_appearance(scale, "default", "ask"))
                self.app.processEvents()
                self.assertEqual(self.window.title_bar.height(), round(42 * scale / 100))
                self.assertEqual(tabs._pages, pages)
                self.assertEqual(self.window.close_btn.iconSize().width(), round(20 * scale / 100))
        self.assertTrue(self.window.set_appearance(100, "SimSun", "tray"))
        saved = config_manager.ConfigManager().load()
        self.assertEqual(saved.get("ui", "font"), "SimSun")
        self.assertEqual(saved.get("runtime", "close_button_action"), "tray")

    def test_child_dialog_does_not_restore_maximized_parent(self):
        self.window.showMaximized()
        self.app.processEvents()
        dialog = MessageDialog("测试", "关闭子窗口不改变主窗口状态。", self.window)
        dialog.show()
        self.app.processEvents()
        dialog.reject()
        self.app.processEvents()
        self.assertTrue(self.window.isMaximized())
        dialog.deleteLater()

    def test_exit_waits_for_service_activity(self):
        with patch.object(type(self.service), "has_activity", new_callable=PropertyMock) as busy, \
             patch.object(self.service, "shutdown") as shutdown, \
             patch("modules.desktop_shell.crack_application.ConfirmDialog.exec", return_value=1):
            busy.return_value = True
            self.window.request_exit()
            shutdown.assert_called_once()
            self.assertFalse(self.window._exiting)
            busy.return_value = False
            self.window._finish_exit_if_idle()
            self.assertTrue(self.window._exiting)


if __name__ == "__main__":
    unittest.main()
