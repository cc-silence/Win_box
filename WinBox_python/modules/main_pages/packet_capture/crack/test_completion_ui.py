"""完成动作的真实页面设置与回收接线；临时配置、离屏 Qt、无电源调用。"""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication, QLabel

from modules.capture_services.capture_service import CaptureService
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.background_job import CrackBackgroundJob
from modules.crack_services.crack_service import CrackService
from modules.main_pages.packet_capture_page import PacketCapturePage


class CompletionUiTests(unittest.TestCase):
    """页面释放不取消服务倒计时；保存、运行期编辑及重建均读取当前选择。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_live_choice_save_rebuild_and_service_owned_countdown(self):
        with tempfile.TemporaryDirectory() as root, \
                patch("modules.platform_services.windows_power.perform_power_action") as power, \
                patch.object(CrackBackgroundJob, "start") as start:
            manager = CaptureSettingsManager(Path(root) / "settings.json")
            manager.save({"crack": {"after_action": "sleep", "auto_open_dir": False}})
            capture, service = CaptureService(), CrackService()
            page = None
            now = [100.0]
            service.completion_action.clock = lambda: now[0]
            try:
                page = PacketCapturePage(capture, crack_service=service, settings_manager=manager)
                self.assertEqual(service._current_preferences()["after_action"], "sleep")
                service.snapshot = replace(service.snapshot, task_state="running")
                service.snapshotChanged.emit(service.snapshot)
                combo = page.crack_tab.work_page.tools.after_combo
                self.assertTrue(combo.isEnabled())
                combo.setCurrentIndex(2)
                self.assertEqual(service._current_preferences()["after_action"], "hibernate")
                self.assertEqual(manager.load()["crack"]["after_action"], "hibernate")
                service._on_queue_done({"failed": 0, "cracked": 0})
                action = service.completion_action
                dialog = action.dialog
                self.assertTrue(dialog.isVisible())
                self.assertFalse(page.has_background_activity())
                self.assertEqual(dialog.windowModality(), Qt.NonModal)
                self.assertEqual(len(action.results), 1)
                page.dispose()
                page.deleteLater()
                page = None
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                self.assertTrue(dialog.isVisible())
                now[0] = 110.0
                action.timer.timeout.emit()
                self.assertIn("20", dialog.findChild(QLabel, "settingsHint").text())
                page = PacketCapturePage(capture, crack_service=service, settings_manager=manager)
                combo = page.crack_tab.work_page.tools.after_combo
                self.assertEqual(combo.currentIndex(), 2)
                combo.setCurrentIndex(3)
                self.assertEqual(action.deadline, 130)
                self.assertIn("关机", dialog.findChild(QLabel, "settingsHint").text())
                combo.setCurrentIndex(0)
                self.assertIsNone(action.dialog)
                self.assertEqual(manager.load()["crack"]["after_action"], "none")
                now[0] = 140.0
                action.timer.timeout.emit()
                start.assert_not_called()
                power.assert_not_called()
            finally:
                if page is not None:
                    page.dispose()
                    page.close()
                    page.deleteLater()
                service.shutdown()
                service.deleteLater()
                capture.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
