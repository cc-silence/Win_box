"""CPU 后台调度与字典页增量状态回放回归；只使用临时合成数据。"""
import ctypes
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, get_ident
from unittest.mock import patch

from modules.platform_services.cpu_compute_priority import prepare_cpu_worker


@unittest.skipUnless(sys.platform == "win32", "Windows scheduling policy")
class CpuPriorityTests(unittest.TestCase):
    @staticmethod
    def priority():
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentThread.restype = wintypes.HANDLE
        kernel.GetThreadPriority.argtypes = [wintypes.HANDLE]
        kernel.GetThreadPriority.restype = ctypes.c_int
        return kernel.GetThreadPriority(kernel.GetCurrentThread())

    def test_three_workers_only_and_ui_priority_unchanged(self):
        before = self.priority()
        barrier = Barrier(3)
        def work():
            prepare_cpu_worker()
            prepare_cpu_worker()
            barrier.wait(timeout=5)
            return get_ident(), self.priority()
        with ThreadPoolExecutor(max_workers=3) as pool:
            values = list(pool.map(lambda _: work(), range(3)))
        self.assertEqual(len({identity for identity, _ in values}), 3)
        self.assertEqual([priority for _, priority in values], [-2] * 3)
        self.assertEqual(self.priority(), before)

    def test_ui_thread_cannot_be_demoted(self):
        before = self.priority()
        with self.assertRaisesRegex(RuntimeError, "CPU"):
            prepare_cpu_worker()
        self.assertEqual(self.priority(), before)

    def test_cpu_runner_uses_policy_and_preserves_selected_threads(self):
        from modules.crack_services import test_native_cpu as fixtures
        from modules.crack_services import native_cpu_runner as cpu
        fixture = fixtures.NativeCpuTests()
        fixture.setUp()
        try:
            fixture.plan.cpu_threads = 3
            fixture.dictionary.write_bytes(b"incorrect\n" * 48 + b"password\n")
            priorities = []
            original = cpu.verify_candidate
            def verify(password, records):
                priorities.append((get_ident(), self.priority()))
                return original(password, records)
            with patch.object(cpu, "verify_candidate", side_effect=verify):
                result = fixture.runner.run()
            self.assertTrue(result["cracked"], result)
            self.assertEqual(result["password"], "password")
            self.assertLessEqual(len({identity for identity, _ in priorities}), 3)
            self.assertTrue(priorities)
            self.assertEqual({level for _, level in priorities}, {-2})
            self.assertEqual({p["workers"] for p in fixture.progress if "workers" in p}, {"3"})
        finally:
            fixture.tearDown()
            fixture.doCleanups()


class DictionaryBusyRefreshTests(unittest.TestCase):
    def test_progress_does_not_rewrite_unchanged_item_flags(self):
        from test_visual_shell import VisualShellTests
        from modules.main_pages.packet_capture.crack.dictionary_settings_page import DictionarySettingsPage
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QTreeWidgetItem
        VisualShellTests.setUpClass()
        fixture = VisualShellTests()
        fixture.setUp()
        try:
            tabs = fixture.window.page.crack_tab
            for i in range(tabs.tabs.count()):
                tabs.tabs.setCurrentIndex(i)
                fixture.app.processEvents()
            page = fixture.window.findChild(DictionarySettingsPage)
            page.dict_list.clear()
            for i in range(100):
                page.dict_list.addTopLevelItem(QTreeWidgetItem([str(i)]))
            changes = []
            page.dict_list.model().dataChanged.connect(lambda *_: changes.append(1))
            fixture.service.snapshot = replace(fixture.service.snapshot, task_state="running")
            page._apply_busy_state(fixture.service.snapshot)
            changes.clear()
            for _ in range(20):
                page._apply_busy_state(fixture.service.snapshot)
            self.assertEqual(changes, [])
            item = QTreeWidgetItem(["new"])
            page.dict_list.addTopLevelItem(item)
            page._apply_busy_state(fixture.service.snapshot)
            self.assertFalse(item.flags() & Qt.ItemIsUserCheckable)
            fixture.service.snapshot = replace(fixture.service.snapshot, task_state="idle")
            page._apply_busy_state(fixture.service.snapshot)
            self.assertTrue(item.flags() & Qt.ItemIsUserCheckable)
            self.assertTrue(page.dict_add_button.isEnabled())
        finally:
            fixture.service.snapshot = replace(fixture.service.snapshot, task_state="idle")
            fixture.tearDown()
            fixture.doCleanups()


if __name__ == "__main__":
    unittest.main()
