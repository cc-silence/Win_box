"""更新目录扫描退出回归：真实线程、模拟运行时服务，不退出测试进程。"""
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock, patch
import unittest

from PySide6.QtCore import QObject, QTimer

from modules.desktop_shell.resident_runtime import ResidentRuntime
from modules.main_pages.test_update_package_scan import ScanTestCase


class ScanExitRuntime(ResidentRuntime):
    """仅装配正式退出所需对象，不启动托盘、下载、审计或其他系统服务。"""
    def __init__(self, controller):
        QObject.__init__(self)
        self._exiting = self._exit_complete = self._exit_preparing = False
        self._update_scan_exit_controller = None
        self._timer = QTimer(self)
        self._features = [Mock()]
        self._features[0].is_busy.return_value = False
        self._log_export_service = SimpleNamespace(active=False, cancel=Mock())
        self._download_service = Mock(main_window_blocking_tasks=[], is_starting=False)
        self._version_checker = None
        self._startup_firewall_controller = SimpleNamespace(active=False)
        self.cache_maintenance = SimpleNamespace(active=False)
        cleaner = SimpleNamespace(active=False, shutdown=Mock(side_effect=lambda done: done()))
        self.main_window = SimpleNamespace(
            software_update_page=SimpleNamespace(package_scan=controller), cleanup_feature=cleaner,
            memory_cleanup_blockers=lambda: ['scan'] if controller and controller.active else [],
            prepare_for_runtime_dispose=Mock(), deleteLater=Mock())
        self.tray_controller = Mock()


class ScanExitTests(ScanTestCase):
    def runtime(self, controller):
        runtime = ScanExitRuntime(controller)
        self.addCleanup(runtime.deleteLater)
        self.stack.enter_context(patch('modules.settings_pages.settings_leave_guard.confirm_main_window_leave', return_value=True))
        application = self.stack.enter_context(patch('modules.desktop_shell.resident_runtime.QApplication'))
        return runtime, application.instance.return_value.quit

    def test_exit_cancels_scan_waits_for_real_finished_and_quits_once(self):
        release, cleaned, started = Event(), [], []
        controller = self.controller(lambda: 1, worker_factory=self.gated_factory([release], cleaned, started))
        delivered = Mock()
        controller.resultReady.connect(delivered)
        controller.request()
        self.until(lambda: controller._outcome is not None)
        runtime, quit_app = self.runtime(controller)
        window = runtime.main_window
        self.assertEqual(runtime.idle_blockers(), ['scan'])
        runtime.exit_application()
        runtime.exit_application()
        self.assertTrue(runtime._exiting)
        self.assertTrue(controller._cancel_event.is_set())
        self.assertTrue(controller.active)
        runtime._finish_exit()
        self.app.processEvents()
        quit_app.assert_not_called()
        window.prepare_for_runtime_dispose.assert_not_called()
        window.deleteLater.assert_not_called()
        release.set()
        self.until(lambda: quit_app.called)
        self.assertEqual(cleaned, [1])
        self.assertFalse(controller.active)
        self.assertIsNone(runtime.main_window)
        delivered.assert_not_called()
        runtime._finish_exit()
        controller.idle.emit()
        self.app.processEvents()
        quit_app.assert_called_once()
        runtime.tray_controller.close.assert_called_once()
        window.prepare_for_runtime_dispose.assert_called_once()
        window.deleteLater.assert_called_once()
        runtime._features[0].stop.assert_called_once()

    def test_scan_finished_still_waits_for_other_exit_blocker(self):
        release, cleaned, started = Event(), [], []
        controller = self.controller(lambda: 1, worker_factory=self.gated_factory([release], cleaned, started))
        controller.request()
        self.until(lambda: controller._outcome is not None)
        runtime, quit_app = self.runtime(controller)
        runtime.cache_maintenance.active = True
        runtime.exit_application()
        release.set()
        self.until(lambda: not controller.active)
        self.app.processEvents()
        quit_app.assert_not_called()
        runtime.cache_maintenance.active = False
        runtime._cache_activity_changed()
        quit_app.assert_called_once()

    def test_exit_before_initial_scan_prevents_late_request(self):
        prepare = Mock()
        controller = self.controller(prepare)
        runtime, quit_app = self.runtime(controller)
        runtime.exit_application()
        controller.request()
        self.app.processEvents()
        self.assertFalse(controller.active)
        prepare.assert_not_called()
        quit_app.assert_called_once()


if __name__ == '__main__':
    unittest.main()
