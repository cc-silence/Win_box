"""Event driven automatic update and completion dialog smoke tests."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from configparser import ConfigParser
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from PySide6.QtCore import QObject, Signal, QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QWidget, QPushButton
from modules.desktop_shell.app_update_presenter import AppUpdatePresenter
from modules.desktop_shell.update_archive_result import show_archive_result
from modules.app_update_services.manifest import Release
APP=QApplication.instance() or QApplication([])

class Runtime(QObject):
    activityChanged=Signal()

class AutoArchiveTests(unittest.TestCase):
    def setUp(self):
        self.runtime=Runtime();self.runtime._exiting=False
        self.runtime.config=ConfigParser();self.runtime.main_window=QWidget();self.runtime.main_window.show()
        self.blockers=[];self.runtime.idle_blockers=lambda **kwargs:list(self.blockers)
        self.runtime.exit_application=Mock()
        self.p=AppUpdatePresenter('2.1.3_alpha',self.runtime)
        self.p._release=Release('2.1.4_alpha','Notes','https://example.com/update.zip','a'*64,10,'2026-10-22',catalog={'files':[]})
        self.p.state='available';self.p.plan={'conflicts':[],'download_bytes':10,'restart_required':True}
        self.flow=self.p.auto_archive

    def tearDown(self):
        self.p.stop();APP.removeEventFilter(self.p)
        self.runtime.main_window.close();self.runtime.main_window.deleteLater();self.runtime.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)

    def events(self):
        for _ in range(5):APP.processEvents()

    def test_download_worker_must_finish_and_other_tasks_drain_before_install(self):
        with tempfile.TemporaryDirectory() as folder,patch('modules.platform_services.windows_user_paths.current_user_desktop',return_value=Path(folder)),patch('modules.platform_services.app_update_install.launch_helper') as launch:
            def download(**kwargs):
                self.p._worker=Mock(download=True);self.p.state='downloading'
            with patch.object(self.p,'prepare_plan',side_effect=download) as prepare:
                self.flow.start();self.events();prepare.assert_called_once_with(download=True)
            self.blockers=['other download']
            self.p._transfer_result({'stage':'stage','download_bytes':10,'conflicts':[],'restart_required':True})
            self.events();launch.assert_not_called()
            self.p._transfer_finished();self.events();launch.assert_not_called()
            self.blockers=[];self.runtime.activityChanged.emit();self.events()
            self.assertEqual(launch.call_count,1);self.runtime.exit_application.assert_called_once()
            self.runtime.activityChanged.emit();self.events();self.assertEqual(launch.call_count,1)
            self.assertEqual(launch.call_args.kwargs['desktop_archive'],folder)

    def test_resource_only_update_installs_in_place_without_restart(self):
        def start_inplace(**kwargs):
            self.p.state='installing';self.p._install_worker=Mock()
        with tempfile.TemporaryDirectory() as folder,patch('modules.platform_services.windows_user_paths.current_user_desktop',return_value=Path(folder)),patch.object(self.p,'start_inplace_update',side_effect=start_inplace) as start:
            self.p.plan={'stage':'stage','download_bytes':10,'conflicts':[],'restart_required':False}
            self.p.state='ready'
            self.flow.start();self.events()
            self.assertEqual(start.call_args.kwargs['desktop'],folder)
            self.assertFalse(start.call_args.kwargs['announce'])
            self.assertTrue(self.flow._inplace_started)

    def test_inplace_result_shows_archive_result_without_restart(self):
        def start_inplace(**kwargs):
            self.p.state='installing';self.p._install_worker=Mock()
        with tempfile.TemporaryDirectory() as folder,patch.object(self.p,'start_inplace_update',side_effect=start_inplace):
            self.p.plan={'stage':'stage','download_bytes':10,'conflicts':[],'restart_required':False}
            self.p.state='ready'
            self.flow.start();self.events()
            archive=Path(folder)/'result.zip';archive.write_bytes(b'fixture')
            self.p._inplace_announce=False
            self.p._install_worker=None
            self.p._inplace_result({'status':'applied','archive_path':str(archive)})
            self.events()
            self.assertFalse(self.flow.active)
            self.assertIsNotNone(self.p.dialog)
            self.assertEqual(self.p.dialog.windowTitle(),'压缩完成')

    def test_inplace_result_signals_page_refresh(self):
        """就地安装完成发出独立信号，下载页不重启也能重读新配置。"""
        received=[]
        self.p.inplaceInstalled.connect(lambda payload:received.append(payload))
        self.p._release=replace(self.p._release,resource_revision=4)
        self.p._inplace_announce=False
        result={'status':'applied'}
        self.p._inplace_result(result)
        self.events()
        self.assertEqual(received,[result])
        self.assertEqual(self.p.checker.resource_revision,4)

    def test_progress_changes_do_not_signal_install_completion(self):
        """高频状态变化不能冒充安装完成，否则每次下载进度都会重建软件列表。"""
        received=[]
        self.p.inplaceInstalled.connect(lambda payload:received.append(payload))
        self.p._inplace_progress(1,2,'x.py')
        self.p._transfer_progress(1,2,'x.py')
        self.p.stateChanged.emit()
        self.events()
        self.assertEqual(received,[])

    def test_main_window_refresh_handler_reuses_existing_entries(self):
        """主窗口收到完成信号后同时刷新软件下载页和常用脚本页。"""
        import main as app_main
        window=Mock()
        app_main.MainWindow._on_inplace_installed(window,{'status':'applied'})
        window.refreshSoftwareDownloadPage.assert_called_once_with()
        window.refreshQuickSettingsPage.assert_called_once_with()

    def test_cancel_never_hands_off_install(self):
        with patch.object(self.p,'prepare_plan'),patch('modules.platform_services.app_update_install.launch_helper') as launch:
            self.flow.start();self.flow.dialog.reject();self.events()
            self.assertFalse(self.flow.active);launch.assert_not_called()

    def test_conflict_and_failed_download_stop_automation(self):
        self.p.plan['conflicts']=['custom.py']
        with patch.object(self.p,'prepare_plan') as download:
            self.flow.start();self.events();download.assert_not_called();self.assertFalse(self.flow.active)
        self.flow.cancel();self.p.plan['conflicts']=[];self.p.state='error';self.p.error='Network failure'
        self.flow.start();self.events();self.assertFalse(self.flow.active)
        self.assertEqual(self.flow.dialog.message.text(),'Network failure')

    def test_button_is_middle_green_and_larger_in_both_themes(self):
        for theme in ('dark.qss','light.qss'):
            self.runtime.config.read_dict({'ui':{'theme':theme}})
            with patch('modules.common_widgets.common_dialogs.ConfigManager.load', return_value=self.runtime.config):
                self.p._present_if_visible(force=True);self.events()
            dialog=self.p.dialog
            buttons=dialog.findChildren(QPushButton)
            action=next(b for b in buttons if b.property('archiveAction'))
            self.assertTrue(action.property('updateAvailable'));self.assertGreaterEqual(action.minimumHeight(),46)
            pixel=action.grab().toImage().pixelColor(action.width()//2,8).name()
            self.assertEqual(pixel,'#e8f7ef' if theme=='light.qss' else '#1d402d')
            layout=dialog.button_layout
            order=[layout.itemAt(i).widget() for i in range(layout.count()) if layout.itemAt(i).widget()]
            self.assertEqual(order.index(action),1)
            dialog.reject();self.events()

    def test_shared_progress_widget_theme_and_compact_layout(self):
        from modules.common_widgets.task_progress_dialog import TaskProgressDialog
        from modules.common_widgets.rounded_progress_bar import RoundedProgressBar
        for light in (True, False):
            self.runtime.config.read_dict({'ui': {'theme': 'light.qss' if light else 'dark.qss'}})
            self.p._worker = Mock(download=False)
            self.p.state = 'planning'
            with patch('modules.common_widgets.common_dialogs.ConfigManager.load', return_value=self.runtime.config):
                self.flow.start()
            self.events()
            dialog = self.flow.dialog
            self.assertIsInstance(dialog, TaskProgressDialog)
            self.assertIsInstance(dialog.bar, RoundedProgressBar)
            self.assertEqual(dialog.bar.objectName(), 'taskDialogProgressBar')
            self.assertEqual((dialog.bar.minimum(), dialog.bar.maximum()), (0, 0))
            self.assertEqual(dialog.bar.height(), 6)
            busy = dialog.bar.grab().toImage()
            self.assertFalse(any(busy.pixelColor(x, busy.height() // 2).green() > max(
                busy.pixelColor(x, busy.height() // 2).red(), busy.pixelColor(x, busy.height() // 2).blue()) + 10
                for x in range(busy.width())))
            self.p.state = 'downloading'; self.p.download_total = 100; self.p.download_completed = 50
            self.flow.advance(); self.events()
            self.assertEqual(dialog.bar.value(), 500)
            self.assertIn('50%', dialog.message.text())
            image = dialog.bar.grab().toImage()
            self.assertEqual(image.pixelColor(image.width() // 4, image.height() // 2).name(), '#5ba0e0' if light else '#0078d4')
            self.assertEqual(dialog.height(), dialog.layout().totalHeightForWidth(dialog.width()))
            self.p._worker = None; self.flow.cancel(); self.events()

    def test_shared_cancel_waits_for_worker_cleanup_and_never_installs(self):
        self.p._worker = Mock(download=True)
        worker = self.p._worker
        self.p.state = 'downloading'
        with patch('modules.platform_services.app_update_install.launch_helper') as launch:
            self.flow.start(); self.events()
            dialog = self.flow.dialog
            dialog.request_cancel(); self.events()
            worker.cancel.assert_called_once()
            self.assertTrue(dialog.cancelling)
            self.assertFalse(dialog.cancel_button.isEnabled())
            self.assertIs(self.flow.dialog, dialog)
            self.p._transfer_finished(); self.events()
            self.assertIsNone(self.flow.dialog)
            worker.cancel.assert_called_once(); launch.assert_not_called()

    def test_result_reveal_uses_file_selection_and_reports_missing_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'result.zip';path.write_bytes(b'fixture')
            show_archive_result(self.p,{'status':'applied','archive_path':str(path)})
            self.events();dialog=self.p.dialog
            buttons=dialog.findChildren(QPushButton)
            locate=next(b for b in buttons if b.objectName()=='settingsPrimaryButton')
            with patch('modules.platform_services.windows_shortcuts.select_file_in_explorer') as select:
                locate.click();select.assert_called_once_with(path)
            dialog.reject();self.events();path.unlink()
            show_archive_result(self.p,{'status':'applied','archive_path':str(path)})
            self.events()
            self.assertFalse(any(b.objectName()=='settingsPrimaryButton' for b in self.p.dialog.findChildren(QPushButton)))

if __name__=='__main__':unittest.main()
