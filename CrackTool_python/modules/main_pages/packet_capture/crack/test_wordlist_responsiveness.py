"""真实文件任务与页面导航的有界响应测量；不接触用户文件或配置。"""

import time
import unittest
import cProfile
import pstats
from unittest.mock import patch
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QEventLoop, QTimer

from .test_wordlist_tools_ui import WordlistToolsUiTests


class ResponsivenessTests(unittest.TestCase):
    def test_many_files_navigation(self):
        """运行约 6 MiB、120 来源拆分，测量真实标签切换与消息数量。"""
        fixture = WordlistToolsUiTests("test_real_process_keeps_qt_event_loop_responsive")
        fixture.setUpClass()
        fixture.setUp()
        try:
            inputs = []
            for index in range(120):
                path = fixture.root / f"source-{index}.txt"
                path.write_bytes(b"synthetic-line\r\n" * 3200)
                inputs.append(str(path))
            fixture.service.set_preferences(dict(inputs=inputs, output_dir=str(fixture.root / "out"),
                operation="split", split_parts=2, performance="balanced"))
            from modules.capture_services.capture_service import CaptureService
            from modules.main_pages.packet_capture_page import PacketCapturePage
            capture = CaptureService()
            full = PacketCapturePage(capture, settings_manager=fixture.manager, crack_service=fixture.owner)
            fixture.pages.append(full)
            full.resize(1100, 760)
            full.tabs.setCurrentIndex(1)
            full.show()
            page = full.crack_tab
            page.tabs.setCurrentWidget(page.tools_page)
            fixture.app.processEvents()
            loop, navigation, watchdog = QEventLoop(), QTimer(), QTimer()
            stamps, durations, progress = [], [], []
            def navigate():
                stamps.append(time.monotonic())
                started = time.monotonic()
                page.tabs.setCurrentWidget(page.tools_page if len(stamps) % 2 else page.settings_page)
                durations.append(time.monotonic() - started)
            navigation.setInterval(20)
            navigation.timeout.connect(navigate)
            watchdog.setSingleShot(True)
            watchdog.timeout.connect(loop.quit)
            fixture.service.snapshotChanged.connect(lambda state: progress.append(state["phase"]))
            fixture.service.activityChanged.connect(lambda: loop.quit() if not fixture.service.is_busy else None)
            started = time.monotonic()
            profiler = cProfile.Profile()
            profiler.enable()
            navigation.start()
            watchdog.start(30000)
            fixture.service.start_async()
            with patch.object(fixture.manager, "save_crack_navigation", wraps=fixture.manager.save_crack_navigation) as saved:
                loop.exec()
                self.assertEqual(saved.call_count, 0, "navigation must not write during switching")
            navigation.stop()
            watchdog.stop()
            profiler.disable()
            pstats.Stats(profiler).sort_stats("cumulative").print_stats(12)
            elapsed = time.monotonic() - started
            gap = max((b - a for a, b in zip(stamps, stamps[1:])), default=elapsed)
            print(f"NAV files=120 bytes=6144000 elapsed={elapsed:.3f}s signals={len(progress)} "
                  f"navigation={len(stamps)} max_gap={gap:.3f}s max_switch={max(durations, default=0):.3f}s")
            self.assertFalse(fixture.service.is_busy)
            self.assertEqual(fixture.service.snapshot["state"], "completed")
            self.assertEqual(len(fixture.service.snapshot["result"]["files"]), 240)
            self.assertLess(gap, 0.5)
            self.assertLess(len(progress), 100)
            self.assertGreater(len(progress), 3)
            expected_tab = full.settings["crack"]["last_tab"]
            from main import MainWindow
            window = SimpleNamespace(packet_capture_page=full, _page_idle_reclaimer=Mock(),
                                     settings_window=None, hide=Mock(), ui=None)
            MainWindow.prepare_for_runtime_dispose(window)
            self.assertIsNone(window.packet_capture_page)
            fixture.pages.remove(full)
            full.close()
            full.deleteLater()
            self.assertEqual(fixture.manager.load()["crack"]["last_tab"], expected_tab)
        finally:
            fixture.tearDown()


if __name__ == "__main__":
    unittest.main()
