"""复查回归：真实事件循环与离屏页面，所有外部进程和电源动作隔离。"""

import gc
import os
import sys
import tempfile
import unittest
import weakref
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QItemSelectionModel, QTimer
from PySide6.QtWidgets import QApplication

from modules.capture_services.capture_service import CaptureService
from modules.capture_services.openwrt.password_verification import OpenWrtPasswordVerifier
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.main_pages.packet_capture_page import PacketCapturePage
from .crack_service import CrackService
from .hash_import import import_handshake_files
from .models import CrackTarget, CrackProgress


def pmkid(ap="001122334455", ssid="66697874757265"):
    return f"WPA*01*{'11' * 16}*{ap}*66778899aabb*{ssid}***\n"


class ReviewRegressions(unittest.TestCase):
    """验证异步所有权、异常恢复、配置保存及增量刷新。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.service = CrackService()
        self.capture = CaptureService()
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.pages = []
        self.addCleanup(patch.stopall)
        patch("subprocess.Popen", side_effect=AssertionError("No real process")).start()
        patch("modules.crack_services.hashcat_runner.is_windows", return_value=False).start()

    def tearDown(self):
        from shiboken6 import isValid
        if isValid(self.service):
            self.service.shutdown()
        for page in self.pages:
            page.dispose()
            page.close()
            page.deleteLater()
        self.capture.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def finish(self):
        loop = QEventLoop()
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        self.service.activityChanged.connect(loop.quit)
        deadline.start(3000)
        if self.service.is_busy:
            loop.exec()
        deadline.stop()
        self.service.activityChanged.disconnect(loop.quit)
        self.assertFalse(self.service.is_busy)

    def page(self):
        page = PacketCapturePage(self.capture, settings_manager=self.manager,
                                 crack_service=self.service, light_theme=True)
        self.pages.append(page)
        return page

    def test_background_mutual_exclusion_cancel_and_main_thread(self):
        started = Event()
        def probe(exe, cancel_event):
            started.set()
            cancel_event.wait(2)
            return "7.1.2", (), ()
        threads = []
        self.service.snapshotChanged.connect(lambda _: threads.append(get_ident()))
        with patch("modules.crack_services.background_job.probe_hashcat", side_effect=probe):
            self.assertTrue(self.service.probe_devices_async("fake.exe"))
            self.assertTrue(started.wait(1))
            self.assertFalse(self.service.probe_devices_async("fake.exe"))
            self.assertFalse(self.service.import_files_async([], {}))
            self.assertFalse(self.service.start_async({}))
            self.assertTrue(self.service.stop_async())
            self.finish()
        self.assertEqual(self.service.snapshot.hashcat_version, "")
        self.assertEqual(set(threads), {get_ident()})

    def test_background_exception_and_thread_start_failure(self):
        messages = []
        self.service.settingsMessageGenerated.connect(lambda text, _: messages.append(text))
        with patch("modules.crack_services.background_job.probe_hashcat", side_effect=OSError("denied")):
            self.assertTrue(self.service.probe_devices_async("fake.exe"))
            self.finish()
        self.assertEqual(self.service.snapshot.task_state, "failed")
        self.assertIn("denied", "".join(messages))
        with patch("modules.crack_services.background_job.CrackBackgroundJob.start", side_effect=RuntimeError("thread")):
            self.assertFalse(self.service.probe_devices_async("fake.exe"))
        self.assertFalse(self.service.is_busy)

    def test_deleted_service_does_not_destroy_worker_signal(self):
        started, release = Event(), Event()
        def probe(exe, cancel_event):
            started.set()
            release.wait(2)
            return "7.1.2", (), ()
        with patch("modules.crack_services.background_job.probe_hashcat", side_effect=probe), \
                patch.object(sys, "excepthook") as unhandled:
            self.service.probe_devices_async("fake.exe")
            self.assertTrue(started.wait(1))
            job = self.service._background_job
            self.service.shutdown()
            self.service.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            release.set()
            job.thread.join(2)
            self.assertFalse(job.thread.is_alive())
            self.app.processEvents()
            unhandled.assert_not_called()

    def test_import_completion_persists_and_page_rebuild_does_not_probe(self):
        source = self.root / "one.22000"
        source.write_text(pmkid(), encoding="ascii")
        targets, _ = import_handshake_files([source], self.root / "import", "")
        with patch.object(self.service, "probe_devices_async") as probe:
            page = self.page()
            with patch("modules.crack_services.background_job.import_handshake_files", return_value=(targets, ())):
                self.assertTrue(self.service.import_files_async([source], {}))
                self.finish()
            from .state_store import CrackStateStore
            self.assertEqual(len(CrackStateStore(self.manager).load()), 1)
            page.dispose()
            self.pages.remove(page)
            reference = weakref.ref(page)
            page.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            del page
            gc.collect()
            self.assertIsNone(reference())
            rebuilt = self.page()
            table = rebuilt.crack_tab.work_page.targets
            self.assertEqual(table.topLevelItemCount(), 1)
            self.assertEqual(table.topLevelItem(0).childCount(), 0)
            probe.assert_not_called()

    def test_save_does_not_rebuild_dictionary_or_duplicate_cpu_save(self):
        self.manager.save({"crack": {"dictionaries": [{"path": str(self.root / "dict.txt"), "enabled": True}]}})
        page = self.page()
        settings = page.crack_tab.settings_page
        dictionaries = page.crack_tab.dictionary_page.dict_list
        item = dictionaries.topLevelItem(0)
        dictionaries.setCurrentItem(item)
        with patch.object(self.manager, "save", wraps=self.manager.save) as save:
            settings.cpu_radio.click()
            self.assertEqual(save.call_count, 1)
        self.assertIs(dictionaries.topLevelItem(0), item)
        self.assertIs(dictionaries.currentItem(), item)
        self.assertEqual(self.manager.load()["crack"]["compute_mode"], "cpu")

    def test_progress_has_no_result_reads_and_preserves_multi_selection(self):
        self.service.snapshot = replace(self.service.snapshot, targets=tuple(
            CrackTarget(hash_file=str(i), status="pending") for i in range(3)), task_state="running")
        page = self.page()
        work = page.crack_tab.work_page
        table = work.targets
        for row in (0, 2):
            table.topLevelItem(row).setSelected(True)
        first = table.topLevelItem(0)
        with patch.object(self.service, "password_for_display") as read:
            for i in range(20):
                self.service.snapshot = replace(self.service.snapshot, progress=CrackProgress(current=i))
                self.service.snapshotChanged.emit(self.service.snapshot)
            read.assert_not_called()
        table.set_targets(self.service.snapshot.targets, busy=False)
        self.assertIs(table.topLevelItem(0), first)
        self.assertEqual(table.selected_target_ids(), tuple(self.service.snapshot.targets[i].target_id for i in (0, 2)))

    def test_native_input_validation_and_network_separation(self):
        source = self.root / "two.22000"
        source.write_text(pmkid() + pmkid("001122334466"), encoding="ascii")
        targets, _ = import_handshake_files([source], self.root / "import", "")
        self.assertEqual(len(targets), 2)
        self.assertNotEqual(targets[0].bssid, targets[1].bssid)
        for target in targets:
            self.assertEqual(len(Path(target.hash_file).read_text().splitlines()), 1)
        for bad in ("garbage", pmkid().replace("WPA*01", "WPA*03"), pmkid().replace("***", "**ff*")):
            source.write_text(bad, encoding="ascii")
            targets, notes = import_handshake_files([source], self.root / "bad", "")
            self.assertFalse(targets)
            self.assertTrue(notes)

    def test_password_whitespace_unicode_error_and_no_unclaimed_secret(self):
        target = CrackTarget(hash_file="fixture", ssid="network\tname\n", source="source")
        self.service._last_options = {"output_dir": str(self.root)}
        path = self.service._write_password_file(target, " pass word ")
        shown = replace(target, result_file=path, status="cracked")
        self.service.snapshot = replace(self.service.snapshot, targets=(shown,))
        self.assertEqual(self.service.password_for_display(shown), " pass word ")
        Path(path).write_bytes(b"\xff\xfe")
        self.assertEqual(self.service.password_for_display(shown), " pass word ")
        from .state_store import legacy_final_password
        self.assertEqual(legacy_final_password(path), "")
        self.service.snapshot = replace(self.service.snapshot, targets=(target,))
        self.service._on_target_done({"index": 0, "cracked": True, "password": "fixture-password"})
        self.assertFalse(self.service._found_passwords)

    def test_dictionary_count_order_duplicates_limit_and_cancel(self):
        path = self.root / "dict.txt"
        path.write_text("\ufeffpassword1\nshort\npassword1\npassword2\npassword3\n", encoding="utf-8")
        with patch("modules.capture_services.openwrt.password_verification._MAX_CANDIDATES", 2):
            self.assertEqual(OpenWrtPasswordVerifier.load_candidates(path), (("password1", "password2"), 3))
        cancel = Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            OpenWrtPasswordVerifier.load_candidates(path, cancel)

    def test_power_action_uses_background_checked_platform_api(self):
        threads = []
        def action(name, **_kwargs):
            threads.append(get_ident())
            raise OSError("synthetic power failure")
        self.service._last_options = {"after_action": "sleep"}
        now = [100.0]
        self.service.completion_action.clock = lambda: now[0]
        with patch("modules.platform_services.windows_power.perform_power_action", side_effect=action):
            self.service._run_after_action()
            self.assertEqual(threads, [])
            now[0] += 30
            self.service.completion_action.tick()
            self.finish()
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads, [get_ident()])
        self.assertIn("synthetic power failure", self.service.snapshot.last_error)

    def test_power_api_checks_failure_and_correct_boolean_arguments(self):
        import subprocess
        from modules.platform_services.windows_power import perform_power_action
        with patch("modules.platform_services.windows_power.subprocess.run", side_effect=subprocess.CalledProcessError(5, "shutdown")):
            with self.assertRaises(subprocess.CalledProcessError):
                perform_power_action("shutdown")
        library = Mock()
        library.SetSuspendState.return_value = True
        with patch("modules.platform_services.windows_power.ctypes.WinDLL", return_value=library):
            perform_power_action("sleep")
            library.SetSuspendState.assert_called_with(False, False, False)
            perform_power_action("hibernate")
            library.SetSuspendState.assert_called_with(True, False, False)
            library.SetSuspendState.return_value = False
            with self.assertRaises(OSError):
                perform_power_action("sleep")

    def test_result_directory_option_and_dialog_secret_cleanup(self):
        target = CrackTarget(hash_file="fixture", source="fixture", ssid="fixture")
        directories = []
        self.service.resultDirectoryRequested.connect(directories.append)
        for enabled in (False, True):
            self.service._last_options = {"output_dir": str(self.root), "auto_open_dir": enabled}
            self.service.snapshot = replace(self.service.snapshot, targets=(target,))
            self.service._on_target_done({"index": 0, "cracked": True, "password": "fixture-password"})
        self.assertEqual(len(directories), 1)
        page = self.page()
        self.service._found_passwords["fixture"] = "fixture-password"
        from modules.main_pages.packet_capture.crack.result_dialog import CrackResultDialog
        with patch("modules.main_pages.packet_capture.crack.result_dialog.CrackResultDialog", wraps=CrackResultDialog):
            page._show_crack_password("fixture", "fixture.txt", "fixture")
            dialog = next(iter(self.service.completion_action.results))
            self.assertEqual(dialog.password_edit.text(), "fixture-password")
            dialog.close()
            self.assertEqual(dialog.password_edit.text(), "")
            self.assertEqual(self.service.completion_action.results, set())
        self.assertFalse(self.service._found_passwords)

    def test_real_queue_with_live_page_and_repeated_release(self):
        import subprocess
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from .test_crack_queue import FakeProcess
        for name in ("fake.exe", "input.22000", "second.22000", "dict.txt"):
            (self.root / name).write_text(pmkid(), encoding="ascii")
        self.service.work_dir = lambda: self.root
        self.service._run_after_action = Mock()
        options = {"hashcat_path": str(self.root / "fake.exe"),
                   "dictionaries": [{"path": str(self.root / "dict.txt"), "enabled": True}]}
        with patch("subprocess.Popen", side_effect=lambda *a, **k: FakeProcess()) as process, patch(
                "modules.crack_services.hashcat_runner.capture_process", return_value=subprocess.CompletedProcess([], 0, b"")), patch(
                "modules.main_pages.packet_capture_page.MessageDialog"):
            for attempt in range(3):
                self.service.snapshot = replace(self.service.snapshot, targets=tuple(CrackTarget(
                    hash_file=str(self.root / name), ssid=name, attempt=attempt) for name in ("input.22000", "second.22000")))
                page = self.page()
                page.resize(1100, 760)
                page.tabs.setCurrentIndex(1)
                page.show()
                self.app.processEvents()
                table = page.crack_tab.work_page.targets
                table.set_masked(True, True)
                rect = table.checkbox_paint.indicator_rect(table.indexFromItem(table.topLevelItem(1), 1))
                QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier,
                                 rect.center())
                self.assertEqual([t.selected for t in self.service.snapshot.targets], [False, True])
                process.reset_mock()
                self.assertTrue(self.service.start_async(options))
                self.finish()
                self.assertEqual([t.status for t in table._targets], ["pending", "exhausted"])
                process.assert_called_once()
                self.assertIn(str(self.root / "second.22000"), process.call_args.args[0])
                page.dispose()
                self.pages.remove(page)
                page.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                self.app.processEvents()
                del page
                gc.collect()

    def test_runtime_exit_keeps_event_loop_until_cleanup(self):
        from PySide6.QtCore import QObject
        from modules.desktop_shell.resident_runtime import ResidentRuntime
        runtime = ResidentRuntime.__new__(ResidentRuntime)
        QObject.__init__(runtime)
        runtime._exiting = False
        runtime._timer = Mock()
        runtime._features = []
        runtime._download_service = None
        runtime._capture_service = None
        runtime._crack_service = self.service
        runtime.tray_controller = Mock()
        runtime.main_window = None
        self.service.snapshot = replace(self.service.snapshot, task_state="running")
        with patch("modules.desktop_shell.resident_runtime.QApplication.instance") as instance:
            runtime.exit_application()
            instance.return_value.quit.assert_not_called()
            runtime.tray_controller.close.assert_not_called()
            self.service.snapshot = replace(self.service.snapshot, task_state="idle")
            self.service.activityChanged.emit()
            instance.return_value.quit.assert_called_once()
            runtime.tray_controller.close.assert_called_once()
        runtime.deleteLater()


if __name__ == "__main__":
    unittest.main()
