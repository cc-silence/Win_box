"""剩余时间服务接线及工作页双主题指标布局离屏回归。"""

import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontDatabase

from modules.crack_services.crack_service import CrackService
from modules.crack_services.models import CrackProgress
from modules.main_pages.packet_capture.capture_page_styles import CapturePageStyleManager
from .crack_work_page import CrackWorkPage


class RemainingMetricsLayoutTests(unittest.TestCase):
    """验证 760/1000 宽度下共享列轴及服务 60 秒速度采样。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if "Microsoft YaHei" not in QFontDatabase.families():
            font = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "msyh.ttc")
            if QFontDatabase.addApplicationFont(font) < 0:
                raise unittest.SkipTest("Application font unavailable for geometry assertions")

    def test_two_themes_widths_and_snapshot_axes(self):
        service = CrackService()
        page = CrackWorkPage(service)
        try:
            styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
            for light in (False, True):
                page.setStyleSheet(styles._capture_stylesheet(light))
                for width in (760, 1000):
                    page.resize(width, 600)
                    page.show()
                    axes = None
                    for cpu in (False, True, False):
                        progress = CrackProgress(title="sample", phase_id="job:compute", total=100, current=50,
                            eta="估算中", detail="预计剩余计算时间；准备时间未计入。", guess="test candidate",
                            speed_unit="candidates/s" if cpu else "H/s", workers="4" if cpu else "",
                            hw="A long compute device name", temperature="50.0 C", utilization="95.0%")
                        service.snapshot = replace(service.snapshot, progress=progress)
                        page.apply_snapshot(service.snapshot)
                        self.app.processEvents()
                        self.assertEqual(page.width(), width)
                        current_axes = tuple(page._status_values[key].x() for key in ("target", "total", "remain", "elapsed"))
                        if axes is not None:
                            self.assertEqual(current_axes, axes)
                        axes = current_axes
                        self.assertEqual(page._status_values["avg"].x(), page._status_values["elapsed"].x())
                        self.assertEqual(page.guess_label.x(), page._status_values["avg"].x())
                        self.assertEqual(page.guess_label.width(), page._status_values["avg"].width())
                        self.assertEqual(page.guess_label.toolTip(), progress.guess)
                        self.assertLess(page.progress.geometry().right(), page.guess_label.x())
                        self.assertGreater(page.progress.width(), width - 550)
                        self.assertEqual(page.device_grid.layout().columnStretch(1), 5)
                        self.assertEqual(page.device_grid.layout().columnStretch(3), 0)
                        if not cpu:
                            self.assertGreater(page.hw_label.width(), page._device_values["temperature"].width())
                        self.assertEqual(page._status_values["eta"].toolTip(), progress.detail)
                        self.assertFalse(page.grab().isNull())
        finally:
            service.snapshotChanged.disconnect(page.apply_snapshot)
            page.close()
            page.deleteLater()
            service.deleteLater()

    def test_target_eta_overrides_dictionary_eta_and_speed_sampling(self):
        service = CrackService()
        try:
            service.snapshot = replace(service.snapshot, task_state="running")
            with patch("modules.crack_services.crack_service.time.monotonic", return_value=100) as clock:
                service._on_progress({"phase_id": "job:compute", "current": 50, "total": 100,
                    "speed": "10 H/s", "eta": "00:00:05", "target_eta": "00:00:25"})
                self.assertEqual(service.snapshot.progress.eta, "00:00:25")
                self.assertEqual(service.snapshot.progress.speed, "10.0 H/s")
                base = service._average_base
                service._on_progress({"event": "eta", "current": 100, "total": 100,
                    "target_eta": "00:00:20", "speed": "100 H/s"})
                self.assertEqual(service.snapshot.progress.current, 50)
                self.assertEqual(service._average_base, base)
                clock.return_value = 110
                service._on_progress({"speed": "20 H/s", "target_eta": "估算中"})
                self.assertEqual(service.snapshot.progress.speed, "10.0 H/s")
                self.assertEqual(service.snapshot.progress.eta, "估算中")
                clock.return_value = 160
                service._on_progress({"speed": "30 H/s"})
                self.assertEqual(service.snapshot.progress.speed, "30.0 H/s")
        finally:
            service.deleteLater()


if __name__ == "__main__":
    unittest.main()
