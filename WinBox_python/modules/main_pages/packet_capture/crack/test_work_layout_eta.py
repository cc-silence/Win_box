"""工作页公共网格与 ETA 提示的离屏验证，不启动计算任务。"""

import os
import unittest
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from modules.crack_services.crack_service import CrackService
from modules.crack_services.models import CrackProgress
from .crack_work_page import CrackWorkPage


class WorkLayoutEtaTests(unittest.TestCase):
    """两种宽度与 CPU/GPU 快照切换不破坏设备宽度及公共列对齐。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_grid_alignment_device_width_and_eta_tooltip_survive_snapshot(self):
        service = CrackService()
        page = CrackWorkPage(service)
        try:
            for width in (760, 1100):
                page.resize(width, 600)
                page.show()
                for cpu in (False, True, False):
                    progress = CrackProgress(title="sample", phase_id="sample:compute", eta="估算中",
                        detail="当前字典剩余 00:00:05；后续工作量未知。", total=100, current=50,
                        hw="A long compute device name", speed_unit="candidates/s" if cpu else "H/s",
                        workers="4" if cpu else "", temperature="50 C", utilization="95 %")
                    service.snapshot = replace(service.snapshot, progress=progress)
                    page.apply_snapshot(service.snapshot)
                    self.app.processEvents()
                    self.assertEqual(page.guess_label.x(), page._status_values["avg"].x())
                    layout = page.device_grid.layout()
                    self.assertEqual(layout.columnStretch(1), 5)
                    self.assertEqual(layout.columnStretch(3), 0)
                    self.assertEqual(page._status_values["eta"].toolTip(), progress.detail)
                    self.assertTrue(page.tools.after_combo.isEnabled())
        finally:
            service.snapshotChanged.disconnect(page.apply_snapshot)
            page.close()
            page.deleteLater()
            service.deleteLater()

    def test_compute_elapsed_excludes_preparation_and_pause(self):
        from unittest.mock import patch
        from modules.crack_services.models import CrackTarget
        service = CrackService()
        try:
            service.snapshot = replace(service.snapshot, targets=(CrackTarget(hash_file="test"),), task_state="running")
            with patch("modules.crack_services.crack_service.time.monotonic", return_value=100) as clock:
                service._on_target_started("test")
                service._on_progress({"phase_id": "job:prepare", "current": 10, "total": 100})
                clock.return_value = 200
                self.assertEqual(service.target_elapsed(), 0)
                service._on_progress({"phase_id": "job:compute", "current": 0, "total": 100})
                clock.return_value = 210
                service._on_progress({"paused": True, "active_at": 210})
                clock.return_value = 310
                self.assertEqual(service.target_elapsed(), 10)
                service._on_progress({"paused": False, "active_at": 310})
                clock.return_value = 320
                service._on_progress({"phase_id": "next:prepare"})
                clock.return_value = 420
                self.assertEqual(service.target_elapsed(), 20)
        finally:
            service.deleteLater()


if __name__ == "__main__":
    unittest.main()
