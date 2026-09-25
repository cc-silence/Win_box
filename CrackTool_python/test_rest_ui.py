"""休息设置保存、主题缩放和完整 CPU 队列回归，所有文件均在临时目录。"""
import time
import unittest
from dataclasses import replace
from pathlib import Path
from PySide6.QtCore import QSignalBlocker
from test_visual_shell import VisualShellTests
from modules.crack_services.models import CrackTarget


class RestUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        VisualShellTests.setUpClass()

    def setUp(self):
        self.fixture = VisualShellTests()
        self.fixture.setUp()
        self.window = self.fixture.window
        self.service = self.fixture.service
        self.tabs = self.window.page.crack_tab
        self.tabs.tabs.setCurrentIndex(self.tabs.TAB_KEYS.index("work"))
        self.fixture.app.processEvents()

    def tearDown(self):
        if getattr(self, "_notice_disconnected", False):
            self.service.taskFinishedNotice.connect(self.window.page._show_crack_result_notice)
        self.fixture.tearDown()
        self.fixture.doCleanups()

    def test_defaults_save_reload_and_no_start_on_reload(self):
        panel = self.tabs.work_page.tools.rest_panel
        self.assertFalse(panel.enabled.isChecked())
        self.assertEqual((panel.interval.value(), panel.duration.value()), (30, 5))
        panel.enabled.setChecked(True)
        panel.interval.setValue(42)
        panel.duration.setValue(7)
        saved = self.window.page.settings_manager.load()["crack"]
        self.assertTrue(saved["rest_enabled"])
        self.assertEqual((saved["rest_interval_minutes"], saved["rest_duration_minutes"]), (42, 7))
        from modules.main_pages.packet_capture.crack.rest_settings_panel import RestSettingsPanel
        self.assertFalse(hasattr(self.tabs.settings_page, "rest_panel"))
        self.assertEqual(self.window.findChildren(RestSettingsPanel), [panel])
        self.assertEqual(self.tabs.collect_settings()["rest_interval_minutes"], 42)
        panel.load_settings(saved)
        self.assertTrue(panel.enabled.isChecked())
        self.assertIsNone(self.service._worker)
        self.assertEqual(self.service.snapshot.task_state, "idle")
        self.assertEqual(self.service.snapshot.rest_status, "")

    def test_four_scales_both_themes_and_rest_controls(self):
        panel = self.tabs.work_page.tools.rest_panel
        for light in (True, False):
            self.window.light_theme = light
            for scale in (100, 125, 150, 175):
                self.window.set_appearance(scale, "default", "ask")
                self.fixture.app.processEvents()
                for control in (panel.interval, panel.duration):
                    self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())
                    self.assertEqual(control.objectName(), "captureSpinBox")
                self.assertIs(self.tabs.settings_page.appearance_panel.parentWidget().layout().itemAt(
                    self.tabs.settings_page.appearance_panel.parentWidget().layout().count() - 2).widget(),
                    self.tabs.settings_page.appearance_panel)
        work = self.tabs.work_page
        self.service._on_progress({"event": "rest_status", "text": "休息中", "can_hold": True})
        self.assertFalse(work.rest_bar.isHidden())
        self.assertFalse(work.rest_hold_button.isHidden())
        self.service._on_progress({"event": "rest_status", "text": "", "can_hold": False})
        self.assertTrue(work.rest_bar.isHidden())

    def test_complete_cpu_queue_with_rest_and_no_task_loss(self):
        self._run_cpu_queue(False)

    def test_enable_rest_during_initially_disabled_cpu_queue(self):
        self._run_cpu_queue(True)

    def _run_cpu_queue(self, enable_during_run):
        from modules.crack_services.test_native_cpu import fixture
        root = self.fixture.root
        dictionary = root / "words.txt"
        dictionary.write_bytes(b"incorrect\n" * 100)
        source = root / "input.22000"
        source.write_text(fixture(), encoding="ascii")
        self.service.snapshot = replace(self.service.snapshot, targets=(CrackTarget(
            hash_file=str(source), source=str(source), ssid="IEEE", selected=True),))
        options = self.window.page.settings_manager.normalize({"crack": {
            "compute_mode": "cpu", "cpu_threads": 1, "try_ssid_password": False,
            "preset_sequential": False, "rest_enabled": not enable_during_run,
            "notify_on_cracked": False, "auto_open_dir": False,
            "dictionary_presets": [{"id": "default", "name": "synthetic",
                                    "dictionaries": [{"path": str(dictionary), "enabled": True}]}],
            "selected_dictionary_presets": ["default"]}})["crack"]
        # 页面进度回调保留，结果通知不进入阻塞式弹窗。
        self.service.taskFinishedNotice.disconnect(self.window.page._show_crack_result_notice)
        self._notice_disconnected = True
        self.assertTrue(self.service.start_async(options))
        schedule = self.service._worker.rest_schedule
        schedule.interval = 0.03
        schedule.duration = 0.08
        seen_rest = []
        live_enabled = False
        def observe(snapshot):
            if snapshot.rest_status:
                seen_rest.append(snapshot.rest_status)
        self.service.snapshotChanged.connect(observe)
        deadline = time.monotonic() + 12
        while self.service.has_activity and time.monotonic() < deadline:
            self.fixture.app.processEvents()
            if enable_during_run and not live_enabled and schedule.phase.endswith("compute"):
                self.assertFalse(schedule.enabled)
                self.tabs.work_page.tools.rest_panel.enabled.setChecked(True)
                self.assertTrue(schedule.enabled)
                self.assertEqual(schedule.worked, 0)
                schedule.interval = 0.03
                schedule.duration = 0.08
                schedule._arm(schedule.interval)
                live_enabled = True
            time.sleep(0.002)
        if enable_during_run:
            self.assertTrue(live_enabled)
        if self.service.has_activity:
            self.service.stop_async()
            grace = time.monotonic() + 3
            while self.service.has_activity and time.monotonic() < grace:
                self.fixture.app.processEvents()
                time.sleep(0.002)
        self.assertFalse(self.service.has_activity)
        self.assertIsNone(self.service._worker)
        self.assertTrue(seen_rest)
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")
        self.assertEqual(self.service.snapshot.rest_status, "")
        self.assertFalse(self.service.snapshot.last_error)
