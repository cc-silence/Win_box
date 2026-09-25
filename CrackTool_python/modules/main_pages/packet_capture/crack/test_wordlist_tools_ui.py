"""字典工具接线验收：临时文件、真实 Qt worker 与离屏页面，不运行外部程序。"""

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from contextlib import contextmanager, ExitStack
from dataclasses import replace
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch, PropertyMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QMimeData, Qt, QTimer, QUrl
from PySide6.QtWidgets import QApplication, QLabel, QGroupBox

from modules.common_widgets.common_dialogs import ConfirmDialog
from modules.config_manager import BASE_DIR
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.crack_service import CrackService
from modules.crack_services.hashcat_runner import HashcatRunner
from modules.crack_services.models import CrackTarget
from modules.crack_services.test_crack_queue import FakeProcess
from modules.crack_services import wordlist_partition_input
from modules.crack_services.wordlist_operations import (
    WordlistCancelled, WordlistRequest, run_wordlist_operation,
)
from modules.desktop_shell.resident_runtime import ResidentRuntime
from ..capture_page_styles import CapturePageStyleManager
from .crack_page import CrackPage


class WordlistToolsUiTests(unittest.TestCase):
    """验证页面到引擎的契约以及常驻所有权、配置和主题回放。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.owner = CrackService()
        self.owner.configure_state(self.manager)
        self.service = self.owner.wordlist_tools
        self.pages = []
        self.a = self.root / "a.txt"
        self.b = self.root / "b.txt"
        self.a.write_bytes(b"\xef\xbb\xbfAlpha\r\nalpha\n\nAlpha\n")
        self.b.write_bytes(b"alpha\n")
        self.service.set_preferences(dict(inputs=[str(self.a)], output_dir=str(self.root / "out")))

    def tearDown(self):
        self.owner.shutdown()
        self.wait_for(lambda: not self.owner.has_activity)
        for page in self.pages:
            page.dispose()
            page.close()
            page.deleteLater()
        self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        self.tmp.cleanup()

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertTrue(predicate(), "Qt task did not complete within five seconds")

    def page(self):
        page = CrackPage(self.owner, self.manager.load()["crack"])
        self.pages.append(page)
        page.tabs.setCurrentWidget(page.tools_page)
        page.resize(760, 540)
        page.show()
        self.app.processEvents()
        return page

    def test_default_auto_and_saved_operation_roundtrip(self):
        for value in ({}, None, {"operation": "invalid"}):
            self.assertEqual(CaptureSettingsManager.normalize_wordlist_tools(value)["operation"], "auto")
        tools = self.page().tools_page
        self.assertEqual(tools.operation.currentData(), "auto")
        self.assertEqual(tools.operation.currentText(), "多文件自动去重")
        tools.operation.setCurrentIndex(tools.operation.findData("merge"))
        self.app.processEvents()
        self.assertEqual(self.manager.load()["crack"]["wordlist_tools"]["operation"], "merge")
        self.assertEqual(self.page().tools_page.operation.currentData(), "merge")

    def test_lazy_pages_reshow_provided_info_panels(self):
        from modules.main_pages.info_panel import InfoPanel
        panels = {"settings": InfoPanel(), "tools": InfoPanel(), "conversion": InfoPanel()}
        page = CrackPage(self.owner, self.manager.load()["crack"], settings_info_panel=panels["settings"],
                         tools_info_panel=panels["tools"], conversion_info_panel=panels["conversion"])
        self.pages.append(page)
        page.resize(1100, 700)
        page.show()
        self.app.processEvents()
        for panel in panels.values():
            self.assertTrue(panel.isHidden())
        self.assertFalse(page.settings_page.info_panel.isHidden())
        tools = page.tools_page
        self.assertIs(tools.info_panel, panels["tools"])
        page.tabs.setCurrentWidget(tools)
        self.app.processEvents()
        self.assertTrue(panels["tools"].isVisible())
        conversion = page.conversion_page
        self.assertIs(conversion.info_panel, panels["conversion"])
        page.tabs.setCurrentWidget(conversion)
        self.app.processEvents()
        self.assertTrue(panels["conversion"].isVisible())

    def test_folder_drop_background_persists_expanded_list_and_reopens(self):
        tools = self.page().tools_page
        folder = self.root / "folder"
        (folder / "nested").mkdir(parents=True)
        first, second = folder / "one.txt", folder / "nested/two.dic"
        first.write_bytes(b"fixture-one\n")
        second.write_bytes(b"fixture-two\n")
        (folder / "ignore.exe").write_bytes(b"ignored")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(folder)), QUrl.fromLocalFile(str(first))])
        event = Mock()
        event.source.return_value = None
        event.mimeData.return_value = mime
        tools.inputs.dropEvent(event)
        event.accept.assert_called_once()
        self.wait_for(lambda: not self.service.has_running_task)
        self.assertEqual(self.service.snapshot["error"], "")
        expected = {str(self.a), str(first), str(second)}
        actual = {str(CaptureSettingsManager.conversion_path(p)) for p in self.service.preferences["inputs"]}
        self.assertEqual(actual, expected)
        self.assertEqual(tools.inputs.count(), 3)
        reopened = self.page().tools_page
        self.assertEqual({reopened.inputs.item(i).data(Qt.UserRole) for i in range(3)}, expected)

    def test_group_password_export_page_action_uses_current_settings(self):
        page = self.page()
        with patch.object(self.owner, "export_group_passwords_async", return_value=True) as export:
            page._group_action("export_passwords", "fixture-group")
        self.assertEqual(export.call_count, 1)
        self.assertEqual(export.call_args.args[0], "fixture-group")
        self.assertIn("output_dir", export.call_args.args[1])

    def test_bad_sources_complete_with_notice_and_preserve_input_list(self):
        tools = self.page().tools_page
        bad = self.root / "bad.txt"
        bad.write_bytes(b"valid-prefix\n\xff\n")
        missing = self.root / "missing.txt"
        self.b.write_bytes(b"password123\n")
        self.service.set_preferences(dict(self.service.preferences,
            inputs=[str(self.b), str(bad), str(missing)], filter_length=True))
        tools.filter_length.setChecked(True)
        notices = []
        self.owner.taskFinishedNotice.connect(lambda *args: notices.append(args))
        tools.start_button.click()
        self.wait_for(lambda: not self.service.has_running_task)
        result = self.service.snapshot
        self.assertEqual(result["state"], "completed", result)
        self.assertEqual(result["error"], "")
        self.assertEqual(len(result["result"]["skipped_sources"]), 1)
        self.assertEqual(result["result"]["skipped_lines"], 1)
        self.assertIn("跳过重复字典 0 个", tools.status.text())
        self.assertIn("编码出错跳过：1 行", tools.status.text())
        self.assertTrue(notices)
        self.assertEqual(tools.inputs.count(), 3)
        self.assertFalse(self.service.has_resume)
        replay = dict(result, result=dict(result["result"], elapsed_seconds=24616.98))
        tools.apply_snapshot(replay)
        self.assertIn("耗时 6 时 50 分 16 秒", tools.status.text())
        self.assertNotIn("24616.98", tools.status.text())

    def test_after_action_roundtrip_and_resources_editable_only_when_paused(self):
        tools = self.page().tools_page
        self.assertEqual(tools.after_action.currentData(), "none")
        tools.after_action.setCurrentIndex(tools.after_action.findData("sleep"))
        self.assertEqual(self.manager.load()["crack"]["wordlist_tools"]["after_action"], "sleep")
        self.service.set_preferences(dict(self.service.preferences,
            resume_dir=str(self.root / "out" / (".wordlist-resume-" + "d" * 32))))
        self.service._snapshot.update(state="paused")
        tools.apply_snapshot(self.service.snapshot)
        self.assertTrue(tools.memory_mb.isEnabled())
        self.assertTrue(tools.performance.isEnabled())
        self.assertFalse(tools.output_dir.isEnabled())
        self.assertFalse(tools.operation.isEnabled())
        tools.performance.setCurrentIndex(tools.performance.findData("high"))
        tools.memory_mb.setValue(1024)
        self.assertEqual(self.service.preferences["performance"], "high")
        self.assertEqual(self.service.preferences["memory_mb"], 1024)
        self.assertEqual(tools.inputs.count(), 1)
        self.assertEqual(tools.pause_button.text(), "继续")
        self.service._worker = Mock()
        try:
            self.service._snapshot.update(state="running")
            tools.apply_snapshot(self.service.snapshot)
            self.assertFalse(tools.memory_mb.isEnabled())
            self.assertFalse(tools.performance.isEnabled())
            self.assertTrue(tools.after_action.isEnabled())
            with self.assertRaises(ValueError):
                self.service.set_preferences(dict(self.service.preferences, memory_mb=2048))
        finally:
            self.service._worker = None

    def test_wordlist_real_completion_starts_shared_countdown(self):
        from modules.crack_services.background_job import CrackBackgroundJob
        self.a.write_bytes(b"valid-password\n\xff\nvalid-suffix\n")
        tools = self.page().tools_page
        tools.filter_length.setChecked(True)
        tools.after_action.setCurrentIndex(tools.after_action.findData("shutdown"))
        notices = []
        self.owner.taskFinishedNotice.connect(lambda *args: notices.append(args))
        with patch.object(CrackBackgroundJob, "start") as power_start:
            tools.start_button.click()
            self.wait_for(lambda: not self.service.has_running_task)
            self.assertEqual(self.service.snapshot["state"], "completed")
            self.assertIsNotNone(self.owner.completion_action.deadline)
            self.assertEqual(self.owner.completion_action.source, "wordlist")
            self.assertFalse(self.service.has_resume)
            self.assertEqual(self.service.snapshot["result"]["skipped_lines"], 1)
            self.assertFalse(notices)
            label = self.owner.completion_action.dialog.findChild(QLabel, "settingsHint")
            self.assertIn("编码出错跳过：1 行", label.text())
            self.owner.completion_action.cancel()
            power_start.assert_not_called()

    def test_real_operations_from_page_and_result_open(self):
        page = self.page()
        tools = page.tools_page
        self.assertEqual(page.tabs.tabText(page.tabs.indexOf(tools)), "字典去重")
        directories = []
        self.assertTrue(tools._append_paths("inputs", [str(self.b)]))
        for operation in ("merge", "auto", "split"):
            tools.operation.setCurrentIndex(tools.operation.findData(operation))
            tools.start_button.click()
            self.wait_for(lambda: not self.owner.has_activity)
            snapshot = self.service.snapshot
            self.assertEqual(snapshot["state"], "completed", snapshot)
            result = snapshot["result"]
            directories.append(result["output_dir"])
            outputs = [Path(path).read_bytes() for path in result["files"]]
            if operation == "split":
                self.assertEqual(b"".join(outputs), self.a.read_bytes() + self.b.read_bytes())
            elif operation == "auto":
                self.assertEqual(set(outputs[0].splitlines()), {b"Alpha", b"alpha", b""})
                self.assertEqual(outputs[1], b"")
            else:
                self.assertEqual(set(outputs[0].splitlines()), {b"Alpha", b"", b"alpha"})
            self.assertIn(str(result["output_lines"]), tools.status.text())
        self.assertEqual(len(set(directories)), 3)
        with patch("modules.main_pages.packet_capture.crack.wordlist_tools_page.QDesktopServices.openUrl", return_value=True) as opened:
            tools.open_button.click()
            self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), Path(directories[-1]))

    def test_duplicate_file_summary_and_empty_output_replay(self):
        self.b.write_bytes(self.a.read_bytes())
        self.service.set_preferences(dict(inputs=[str(self.a), str(self.b)], operation="auto",
                                          output_dir=str(self.root / "out")))
        page = self.page()
        page.tools_page.start_button.click()
        self.wait_for(lambda: not self.owner.has_activity)
        snapshot = self.service.snapshot
        self.assertEqual(snapshot["state"], "completed", snapshot)
        result = snapshot["result"]
        self.assertEqual(result["duplicate_files"], 1)
        self.assertEqual(result["input_lines"], 8)
        self.assertEqual(Path(result["files"][1]).read_bytes(), b"")
        rebuilt = self.page().tools_page
        text = rebuilt.info_panel.info_box.toPlainText()
        self.assertIn("跳过1个完全相同文件", text)
        self.assertIn("输入行数包含被跳过来源", text)
        self.assertIn("保留空输出", text)

    def test_compare_multi_target_selection_config_and_real_execution(self):
        page = self.page()
        tools = page.tools_page
        tools.operation.setCurrentIndex(tools.operation.findData("compare"))
        tools.performance.setCurrentIndex(tools.performance.findData("low"))
        self.b.write_bytes(b"keep\r\nalpha\nkeep\n")
        extra = self.root / "c.txt"
        extra.write_bytes(b"alpha\nonly-c\n")
        original_b, original_c = self.b.read_bytes(), extra.read_bytes()
        self.assertTrue(tools._append_paths("targets", [str(self.b), str(extra)]))
        saved = self.manager.load()["crack"]["wordlist_tools"]
        self.assertEqual(len(saved["targets"]), 2)
        with patch("modules.main_pages.packet_capture.crack.wordlist_tools_page.QFileDialog.getOpenFileNames", return_value=([], "")):
            tools._choose_inputs("targets")
        self.assertEqual(self.manager.load()["crack"]["wordlist_tools"], saved)
        self.assertFalse(tools.target_card.isHidden())
        self.assertTrue(tools.compare_inner_dedup.isVisible())
        self.app.processEvents()
        self.assertTrue(tools.options.isHidden())
        self.assertIs(tools.target_card.parentWidget(), tools.content)
        self.assertIs(tools.options_card.parentWidget(), tools.content)
        self.assertLess(tools.input_card.geometry().bottom(), tools.options_card.geometry().top())
        self.assertFalse(tools.output_dir.isHidden())
        chosen = self.root / "selected-output"
        chosen.mkdir()
        with patch("modules.main_pages.packet_capture.crack.wordlist_tools_page.QFileDialog.getExistingDirectory", return_value=str(chosen)):
            tools.output_button.click()
        saved = self.manager.load()["crack"]["wordlist_tools"]
        self.assertEqual(Path(CaptureSettingsManager.conversion_path(saved["output_dir"])), chosen)
        tools.start_button.click()
        self.assertEqual(Path(self.service._worker.request.output_dir), chosen)
        self.wait_for(lambda: not self.service.is_busy)
        snapshot = self.service.snapshot
        self.assertEqual(snapshot["state"], "completed", snapshot)
        self.assertEqual(snapshot["result"]["priority_class"], 0x40)
        outputs = {Path(path).name: Path(path).read_bytes() for path in snapshot["result"]["files"]}
        self.assertEqual(outputs["去重_b.txt"], b"keep\r\nkeep\n")
        self.assertEqual(outputs["去重_c.txt"], b"only-c\n")
        self.assertEqual(self.b.read_bytes(), original_b)
        self.assertEqual(extra.read_bytes(), original_c)
        self.assertEqual(Path(snapshot["result"]["output_dir"]).parent, chosen)
        self.assertFalse(list(self.root.rglob("*.bak")))
        page.dispose()
        rebuilt = self.page().tools_page
        self.assertEqual(rebuilt.operation.currentData(), "compare")
        self.assertEqual(rebuilt.performance.currentData(), "low")
        self.assertEqual(rebuilt.targets.count(), 2)
        self.assertEqual(Path(rebuilt.output_dir.text()), chosen)
        self.assertIn(snapshot["result"]["files"][0], rebuilt.info_panel.info_box.toPlainText())
        self.assertNotIn("备份", rebuilt.info_panel.info_box.toPlainText())
        portable = CaptureSettingsManager.normalize_wordlist_tools(dict(target=str(BASE_DIR / "b.txt"),
            operation="compare", output_dir=str(BASE_DIR / "results"), performance="invalid"))
        self.assertEqual(portable["targets"][0].replace("\\", "/"), "{APP_DIR}/b.txt")
        self.assertEqual(portable["output_dir"].replace("\\", "/"), "{APP_DIR}/results")
        self.assertEqual(portable["performance"], "balanced")

    def test_compare_legacy_single_target_migrates_to_list(self):
        self.service.set_preferences(dict(operation="compare", inputs=[str(self.a)],
            target=str(self.b), output_dir=str(self.root / "out")))
        self.assertEqual(self.service.preferences["targets"],
                         [CaptureSettingsManager.conversion_path(str(self.b), portable=True)])
        page = self.page()
        tools = page.tools_page
        self.assertEqual(tools.operation.currentData(), "compare")
        self.assertEqual(tools.targets.count(), 1)
        self.assertEqual(Path(tools.targets.item(0).data(Qt.UserRole)), self.b)

    def test_compare_requires_valid_output_before_worker_start(self):
        for output in ("", "relative", "{UNKNOWN}/results", "\\\\server\\share"):
            self.service.set_preferences(dict(operation="compare", inputs=[str(self.a)],
                target=str(self.b), output_dir=output))
            with self.assertRaises(ValueError):
                self.service.start_async()
            self.assertFalse(self.service.is_busy)

    def test_full_factory_theme_zoom_splitter_and_bounded_log_replay(self):
        from modules.capture_services.capture_service import CaptureService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        capture = CaptureService()
        self.addCleanup(capture.deleteLater)
        with patch.object(PacketCapturePage, "_save_info_font_delta") as saved_zoom:
            page = PacketCapturePage(capture, settings_manager=self.manager, crack_service=self.owner)
            self.pages.append(page)
            page.tabs.setCurrentIndex(1)
            page.crack_tab.tabs.setCurrentWidget(page.crack_tab.tools_page)
            page.resize(760, 540)
            page.show()
            self.app.processEvents()
            tools = page.crack_tab.tools_page
            panel = tools.info_panel
            reference = page.crack_settings_info_panel
            self.assertIs(panel, page.wordlist_info_panel)
            self.assertEqual(panel.minimumWidth(), reference.minimumWidth())
            self.assertEqual(tools.splitter.handleWidth(), page.crack_tab.settings_page.settings_splitter.handleWidth())
            for light in (True, False):
                page.style_mgr.set_light_theme(light)
                self.app.processEvents()
                self.assertEqual(panel._light_theme, reference._light_theme)
                self.assertEqual(panel._floating_zoom_controls, reference._floating_zoom_controls)
                self.assertEqual(panel._color_success_messages, reference._color_success_messages)
                self.assertFalse(page.grab().isNull())
                self.assertTrue(tools.rect().contains(tools.stop_button.mapTo(tools, tools.stop_button.rect().center())))
            before = panel.info_box.font().pointSize()
            panel.zoom_in_btn.click()
            self.assertEqual(panel.info_box.font().pointSize(), before + 1)
            saved_zoom.assert_called_once()
            scale = SimpleNamespace(font_pt=lambda: 14)
            page.scale_manager = scale
            with patch.object(page.style_mgr, "_apply_styles"):
                page.apply_scale()
            self.assertIs(panel._scale_manager, scale)
            panel.refresh_font()
            self.assertEqual(panel.info_box.font().pointSize(), 14 + panel._info_font_delta)
            page.scale_manager = None
            page.apply_scale()
            tools.splitter.setSizes([430, 280])
            tools._save_layout()
            sizes = self.service.preferences["splitter_sizes"]
            self.assertEqual(sizes, tools.splitter.sizes())
            page.dispose()
            self.pages.remove(page)
            page.close()
            page.deleteLater()
            for index in range(520):
                self.service.log(f"replay-{index:04d}")
            self.assertEqual(len(self.service.messages), 500)
            rebuilt = self.page().tools_page
            text = rebuilt.info_panel.info_box.toPlainText()
            self.assertNotIn("replay-0019", text)
            self.assertIn("replay-0020", text)
            self.assertEqual(text.count("replay-0519"), 1)
            self.assertEqual(self.manager.load()["crack"]["wordlist_tools"]["splitter_sizes"], sizes)

    def test_dictionary_buttons_equal_left_aligned_theme_scale_and_resize(self):
        from modules.capture_services.capture_service import CaptureService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from modules.main_pages.page_action_buttons import create_page_text_button
        capture = CaptureService()
        self.addCleanup(capture.deleteLater)
        page = PacketCapturePage(capture, settings_manager=self.manager, crack_service=self.owner)
        self.pages.append(page)
        page.tabs.setCurrentIndex(1)
        dictionary = page.crack_tab.dictionary_page
        page.crack_tab.tabs.setCurrentWidget(dictionary)
        buttons = (dictionary.dict_add_button, dictionary.dict_folder_button, dictionary.dict_remove_button)
        reference = create_page_text_button(page.crack_tab.tools_page.input_card, "添加文件夹", "fixture")
        self.assertEqual([b.text() for b in buttons], ["添加文件", "添加文件夹", "移除选中"])
        page.show()
        for light in (False, True):
            for scale in (1.0, 1.25, 1.5, 1.0):
                page.scale_manager = SimpleNamespace(font_pt=lambda offset=0: (10 + offset) * scale,
                                                     px=lambda value: round(value * scale))
                page.style_mgr.set_light_theme(light)
                page.apply_scale()
                widths = []
                for page_width in (1100, 1600):
                    page.resize(page_width, 720)
                    for _ in range(3):
                        self.app.processEvents()
                    actual = [b.width() for b in buttons]
                    self.assertEqual(len(set(actual)), 1, (light, scale, actual))
                    self.assertEqual(actual[0], reference.sizeHint().width(), (light, scale, actual))
                    self.assertEqual(buttons[0].x(), dictionary.dictionary_panel.x())
                    self.assertTrue(all(a.geometry().right() < b.x() for a, b in zip(buttons, buttons[1:])))
                    for button in buttons:
                        self.assertEqual(button.objectName(), "downloadActionButton")
                        self.assertGreater(button.width(), button.fontMetrics().horizontalAdvance(button.text()))
                    widths.append(actual)
                    self.assertFalse(page.grab().isNull())
                self.assertEqual(widths[0], widths[1])

    def test_real_process_keeps_qt_event_loop_responsive(self):
        self.page()
        self.a.write_bytes(b"".join(f"row-{index:08d}\n".encode() for index in range(200000)))
        self.b.write_bytes(self.a.read_bytes())
        self.service.set_preferences(dict(inputs=[str(self.a), str(self.b)], operation="auto",
                                          output_dir=str(self.root / "out")))
        loop, heartbeat, watchdog = QEventLoop(), QTimer(), QTimer()
        stamps = []
        heartbeat.setInterval(10)
        heartbeat.timeout.connect(lambda: stamps.append(time.monotonic()))
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(loop.quit)
        def activity():
            if not self.service.is_busy:
                loop.quit()
        self.service.activityChanged.connect(activity)
        try:
            heartbeat.start()
            watchdog.start(15000)
            self.assertTrue(self.service.start_async())
            loop.exec()
        finally:
            heartbeat.stop()
            watchdog.stop()
            self.service.activityChanged.disconnect(activity)
        self.assertFalse(self.service.is_busy)
        self.assertEqual(self.service.snapshot["state"], "completed", self.service.snapshot)
        self.assertEqual(self.service.snapshot["result"]["duplicate_files"], 1)
        self.assertGreater(len(stamps), 10)
        maximum = max(b - a for a, b in zip(stamps, stamps[1:]))
        print(f"Qt heartbeat: {len(stamps)} events, max gap {maximum:.3f}s")
        self.assertLess(maximum, 0.5)

    def test_wordlist_panels_side_by_side_theme_width_and_modes(self):
        """两主题窄宽窗口中两列上下齐，表单不重叠且底部动作不随滚动。"""
        page = self.page()
        tools = page.tools_page
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        modes = [tools.operation.itemData(i) for i in range(tools.operation.count())]
        self.assertEqual(modes, ["auto", "merge", "compare", "filter", "concatenate", "split"])
        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            for width in (760, 1100):
                page.resize(width, 720)
                for mode in modes:
                    with self.subTest(light=light, width=width, mode=mode):
                        tools.operation.setCurrentIndex(tools.operation.findData(mode))
                        before = tools.collect_preferences()
                        for _ in range(3):
                            self.app.processEvents()
                        origin = tools.input_card.rect().topLeft()
                        left = tools.input_card.mapTo(tools.content, origin)
                        if mode == "compare":
                            right = tools.target_card.mapTo(tools.content, origin)
                            self.assertEqual(left.y(), right.y())
                            self.assertEqual(tools.input_card.geometry().bottom(),
                                             tools.target_card.geometry().bottom())
                            self.assertLess(left.x() + tools.input_card.width(), right.x())
                            if width == 1100:
                                self.assertLessEqual(abs(tools.input_card.width() - tools.target_card.width()), 1)
                            self.assertLess(tools.input_card.mapTo(tools.content, tools.input_card.rect().bottomRight()).y(),
                                            tools.options_card.mapTo(tools.content, tools.options_card.rect().topLeft()).y())
                        else:
                            top_card = tools.options_card
                            right = top_card.mapTo(tools.content, origin)
                            self.assertEqual(left.y(), right.y())
                            self.assertEqual(tools.input_card.mapTo(tools.content, tools.input_card.rect().bottomRight()).y(),
                                             tools.options_card.mapTo(tools.content, tools.options_card.rect().bottomRight()).y())
                            self.assertLess(left.x() + tools.input_card.width(), right.x())
                            if width == 1100:
                                self.assertLessEqual(abs(tools.input_card.width() - tools.options_card.parentWidget().width()), 1)
                        self.assertEqual(tools.target_card.isVisible(), mode == "compare")
                        self.assertTrue(tools.output_dir.isVisible())
                        for control in (tools.performance, tools.memory_mb, tools.split_mode,
                                        tools.split_parts, tools.split_size_mb, tools.output_dir):
                            if control.isVisible():
                                self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())
                        if tools.content.width() > tools.scroll_area.viewport().width():
                            self.assertGreater(tools.scroll_area.horizontalScrollBar().maximum(), 0)
                        self.assertEqual(tools.split_mode.isVisible(), mode == "split")
                        self.assertEqual(tools.split_parts.isVisible(), mode == "split")
                        self.assertFalse(tools.split_size_mb.isVisible())
                        for label in tools.options_card.findChildren(QLabel):
                            if label.isVisible() and not label.wordWrap():
                                self.assertGreaterEqual(label.width(), label.sizeHint().width())
                        for row in [tools.output_row, *tools.split_rows]:
                            widgets = [row.itemAt(i).widget() for i in range(row.count())]
                            widgets = [w for w in widgets if w is not None and w.isVisible()]
                            for a, b in zip(widgets, widgets[1:]):
                                self.assertLess(a.geometry().right(), b.x())
                        buttons = (tools.start_button, tools.stop_button, tools.open_button)
                        positions = [b.mapTo(tools, b.rect().topLeft()) for b in buttons]
                        tools.scroll_area.horizontalScrollBar().setValue(tools.scroll_area.horizontalScrollBar().maximum())
                        tools.scroll_area.verticalScrollBar().setValue(tools.scroll_area.verticalScrollBar().maximum())
                        self.app.processEvents()
                        self.assertEqual(positions, [b.mapTo(tools, b.rect().topLeft()) for b in buttons])
                        for button in buttons:
                            self.assertFalse(tools.content.isAncestorOf(button))
                            self.assertTrue(tools.rect().contains(button.mapTo(tools, button.rect().bottomRight())))
                        self.assertEqual(tools.collect_preferences(), before)
                        self.assertFalse(page.grab().isNull())
        tools.split_mode.setCurrentIndex(tools.split_mode.findData("size"))
        self.assertTrue(tools.split_size_mb.isVisible())
        self.assertFalse(tools.split_parts.isVisible())

    def test_default_cards_ten_pixels_shorter_and_expand_with_window_state(self):
        """显式高度只作最小值，两卡由窗口高度决定；最大化/全屏随布局增高且不保存临时尺寸。"""
        page = self.page()
        tools = page.tools_page
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        self.assertEqual(tools.input_panel.panel_height, 210)
        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            page.showNormal()
            page.resize(1400, 700)
            for key in ("inputs", "targets"):
                tools._set_panel_height(key, 220)
            for _ in range(3):
                self.app.processEvents()
            self.assertEqual(tools.input_panel.panel_height, 220)
            self.assertGreaterEqual(tools.inputs.height(), 220)
            tall = (tools.input_card.height(), tools.options_card.height())
            self.assertEqual(tall[0], tall[1])
            for key in ("inputs", "targets"):
                tools._set_panel_height(key, 210)
            for _ in range(3):
                self.app.processEvents()
            self.assertEqual(tools.input_panel.panel_height, 210)
            self.assertGreaterEqual(tools.inputs.height(), 210)
            # 同一窗口下两卡高度由窗口决定，不随显式偏好伸缩。
            normal = (tools.input_card.height(), tools.options_card.height())
            self.assertEqual(normal, tall)
            saved = tools.collect_preferences()
            for expand in (page.showMaximized, page.showFullScreen):
                expand()
                page.resize(1600, 1000)
                for _ in range(3):
                    self.app.processEvents()
                self.assertIsNone(tools.input_panel.panel_height)
                self.assertGreater(tools.inputs.height(), 210)
                self.assertGreater(tools.input_card.height(), normal[0])
                self.assertGreater(tools.options_card.height(), normal[1])
                self.assertEqual(tools.input_card.height(), tools.options_card.height())
                tools._save_preferences()
                self.assertEqual(tools.collect_preferences(), saved)
                self.assertEqual(self.manager.load()["crack"]["wordlist_tools"]["input_table_height"], 210)
                page.showNormal()
                page.resize(1400, 700)
                for _ in range(3):
                    self.app.processEvents()
                self.assertEqual(tools.input_panel.panel_height, 210)
                self.assertGreaterEqual(tools.inputs.height(), 210)
                self.assertGreaterEqual(tools.input_card.height(), normal[0])
                self.assertGreaterEqual(tools.options_card.height(), normal[1])

    def test_wordlist_layout_preserves_dragged_height_on_rebuild(self):
        """真实手柄拖动保存显式高度，切换模式及重建均保留。"""
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        tools = self.page().tools_page
        self.assertEqual(tools.input_panel.panel_height, 210)
        handle = tools.input_panel.handle
        start = handle.rect().center()
        QTest.mousePress(handle, Qt.LeftButton, pos=start)
        QTest.mouseMove(handle, start + QPoint(0, 60))
        QTest.mouseRelease(handle, Qt.LeftButton, pos=start + QPoint(0, 60))
        height = tools.input_panel.panel_height
        self.assertGreater(height, 210)
        self.assertEqual(self.service.preferences["input_table_height"], height)
        for mode in ("compare", "split", "auto"):
            tools.operation.setCurrentIndex(tools.operation.findData(mode))
            self.app.processEvents()
            self.assertGreaterEqual(tools.inputs.height(), height)
        saved = tools.collect_preferences()
        tools.dispose()
        rebuilt = self.page().tools_page
        self.assertEqual(rebuilt.collect_preferences(), saved)
        self.assertGreaterEqual(rebuilt.inputs.height(), height)

    def test_wordlist_drag_resizes_both_columns_in_all_modes(self):
        """真实拖动期间两列同步伸缩；隐藏页保存不采集瞬时几何。"""
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        page = self.page()
        tools = page.tools_page
        for index in range(tools.operation.count()):
            tools.operation.setCurrentIndex(index)
            for _ in range(3):
                self.app.processEvents()
            before = tools.collect_preferences()
            for dy in (180, -180):
                with self.subTest(mode=tools.operation.currentData(), dy=dy):
                    compare = tools.operation.currentData() == "compare"
                    left_height = tools.input_card.height()
                    right_height = (tools.target_card.height() if compare
                                    else tools.options_card.parentWidget().height())
                    field_top = tools.performance.mapTo(tools.options_card, QPoint()).y()
                    handle = tools.input_panel.handle
                    start = handle.rect().center()
                    QTest.mousePress(handle, Qt.LeftButton, pos=start)
                    QTest.mouseMove(handle, start + QPoint(0, dy))
                    for _ in range(3):
                        self.app.processEvents()
                    delta = tools.input_card.height() - left_height
                    self.assertGreater(delta * dy, 0)
                    if compare:
                        self.assertEqual(tools.target_card.height() - right_height, delta)
                        # 目标卡多一个复选框，窗口富裕时两列表实际高度允许相差该固定内容。
                        self.assertLessEqual(abs(tools.targets.height() - tools.inputs.height()), 40)
                    else:
                        self.assertEqual(tools.options_card.parentWidget().height() - right_height, delta)
                    self.assertEqual(tools.performance.mapTo(tools.options_card, QPoint()).y(), field_top)
                    top_card = tools.target_card if compare else tools.options_card
                    self.assertEqual(tools.input_card.mapTo(tools.content, QPoint()).y(),
                                     top_card.mapTo(tools.content, QPoint()).y())
                    bottom_card = tools.target_card if compare else tools.options_card
                    self.assertEqual(tools.input_card.geometry().bottom(),
                                     bottom_card.mapTo(tools.content, bottom_card.rect().bottomRight()).y())
                    QTest.mouseRelease(handle, Qt.LeftButton, pos=handle.rect().center())
                    self.assertEqual(self.service.preferences["input_table_height"], tools.input_panel.panel_height)
            self.assertEqual(tools.collect_preferences(), before)
        saved = tools.collect_preferences()
        page.tabs.setCurrentWidget(page.work_page)
        page.resize(1100, 760)
        self.app.processEvents()
        tools._save_preferences()
        self.assertEqual(tools.collect_preferences(), saved)
        self.assertEqual(self.manager.load()["crack"]["wordlist_tools"]["input_table_height"], saved["input_table_height"])

    def test_portable_lists_without_32_cap_and_rebuild(self):
        paths = [str(BASE_DIR / "bin" / f"dictionary-{index}.txt") for index in range(45)]
        self.service.set_preferences(dict(inputs=paths, exclusions=paths[:2], operation="difference",
            output_dir=str(BASE_DIR / "results"), memory_mb=8192, split_parts=10000, split_size_mb=17))
        saved = self.manager.load()["crack"]["wordlist_tools"]
        self.assertEqual(len(saved["inputs"]), 45)
        self.assertEqual(saved["operation"], "merge")
        self.assertNotIn("exclusions", saved)
        self.assertTrue(all(path.startswith("{APP_DIR}") for path in saved["inputs"]))
        page = self.page()
        self.assertEqual(page.tools_page.inputs.count(), 45)
        self.assertEqual(page.tools_page.memory_mb.value(), 8192)
        with patch("modules.main_pages.packet_capture.crack.wordlist_tools_page.QFileDialog.getOpenFileNames", return_value=([], "")):
            page.tools_page._choose_inputs("inputs")
        self.assertEqual(saved, self.manager.load()["crack"]["wordlist_tools"])
        page.dispose()
        rebuilt = self.page()
        self.assertEqual(rebuilt.tools_page.inputs.count(), 45)
        self.assertEqual(rebuilt.tools_page.split_parts.maximum(), 10000)
        bad = CaptureSettingsManager.normalize_wordlist_tools(dict(operation=[], memory_mb=1, split_parts=999999))
        self.assertEqual((bad["operation"], bad["memory_mb"], bad["split_parts"]), ("merge", 128, 10000))

    def test_orphan_checkpoint_restores_list_progress_and_continue(self):
        self.a.write_bytes(b"".join(
            f"password{index:08d}\n".encode() for index in range(12000)))
        output = self.root / "recover-out"
        resume_dir = output / (".wordlist-resume-" + "a" * 32)
        request = WordlistRequest(
            "auto", (str(self.a),), str(output), memory_mb=512,
            max_length=64, resume_dir=str(resume_dir),
        )
        cancel = Event()
        original_records = wordlist_partition_input.raw_records

        def records(*args):
            for number, row in enumerate(original_records(*args), 1):
                if number == 4500:
                    cancel.set()
                yield row

        with patch.object(wordlist_partition_input, "raw_records", records), self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, cancel, None)

        manager = CaptureSettingsManager(self.root / "recovery-settings.json")
        stored = manager.load()
        stored["crack"]["wordlist_tools"].update(
            operation="auto", inputs=[], output_dir=str(output), resume_dir="", memory_mb=1024, performance="high")
        manager.save(stored)
        owner = CrackService()
        owner.configure_state(manager)
        service = owner.wordlist_tools
        page = None
        try:
            self.assertTrue(service.has_resume)
            self.assertEqual(
                [Path(CaptureSettingsManager.conversion_path(path))
                 for path in service.preferences["inputs"]],
                [self.a],
            )
            self.assertEqual(service.snapshot["state"], "paused")
            self.assertGreater(service.snapshot["current"], 0)
            self.assertEqual(service.snapshot["total"], 10000)
            self.assertTrue(manager.load()["crack"]["wordlist_tools"]["resume_dir"])

            page = CrackPage(owner, manager.load()["crack"])
            page.tabs.setCurrentWidget(page.tools_page)
            page.resize(760, 540)
            page.show()
            self.app.processEvents()
            tools = page.tools_page
            self.assertEqual(tools.inputs.count(), 1)
            self.assertEqual(Path(tools.inputs.item(0).data(Qt.UserRole)), self.a)
            self.assertTrue(tools.content.isEnabled())
            self.assertTrue(tools.inputs.isEnabled())
            self.assertFalse(tools.inputs.can_edit())
            self.assertFalse(tools.mode_card.isEnabled())
            self.assertTrue(tools.options_card.isEnabled())
            self.assertFalse(tools.output_dir.isEnabled())
            self.assertEqual(tools.memory_mb.value(), 1024)
            self.assertEqual(tools.performance.currentData(), "high")
            self.assertTrue(all(not button.isEnabled()
                                for button in tools._input_action_buttons))
            self.assertTrue(tools.progress.isVisible())
            self.assertGreater(tools.progress.value(), 0)
            self.assertFalse(tools.start_button.isEnabled())
            self.assertEqual(tools.pause_button.text(), "继续")
            self.assertTrue(tools.pause_button.isEnabled())

            def resume_in_thread(value, event, callback):
                self.assertEqual(value.memory_mb, 1024)
                self.assertEqual(value.performance, "high")
                return run_wordlist_operation(value, event, callback)

            with patch(
                    "modules.crack_services.wordlist_tools_service.run_isolated",
                    side_effect=resume_in_thread):
                tools.pause_button.click()
                self.wait_for(lambda: not service.is_busy)
            self.assertEqual(service.snapshot["state"], "completed")
            self.assertFalse(service.has_resume)
            self.assertFalse(resume_dir.exists())
            self.assertEqual(
                [Path(CaptureSettingsManager.conversion_path(path)) for path in
                 manager.load()["crack"]["wordlist_tools"]["inputs"]],
                [self.a],
            )
        finally:
            owner.shutdown()
            self.wait_for(lambda: not owner.has_activity)
            if page is not None:
                page.dispose()
                page.close()
                page.deleteLater()
            owner.deleteLater()

    def test_missing_checkpoint_clears_only_invalid_resume_state(self):
        output = self.root / "missing-recover-out"
        missing = output / (".wordlist-resume-" + "b" * 32)
        manager = CaptureSettingsManager(self.root / "missing-recovery-settings.json")
        stored = manager.load()
        stored["crack"]["wordlist_tools"].update(
            operation="auto", inputs=[str(self.a)], output_dir=str(output),
            resume_dir=str(missing),
        )
        manager.save(stored)
        owner = CrackService()
        owner.configure_state(manager)
        service = owner.wordlist_tools
        page = None
        try:
            self.assertFalse(service.has_resume)
            self.assertEqual(
                [Path(CaptureSettingsManager.conversion_path(path))
                 for path in service.preferences["inputs"]],
                [self.a],
            )
            self.assertEqual(service.snapshot["state"], "idle")
            self.assertIn("已放弃恢复", service.snapshot["detail"])
            self.assertFalse(manager.load()["crack"]["wordlist_tools"]["resume_dir"])
            page = CrackPage(owner, manager.load()["crack"])
            page.tabs.setCurrentWidget(page.tools_page)
            page.show()
            self.app.processEvents()
            self.assertEqual(page.tools_page.inputs.count(), 1)
            self.assertTrue(page.tools_page.start_button.isEnabled())
            self.assertFalse(page.tools_page.pause_button.isEnabled())
        finally:
            owner.shutdown()
            self.wait_for(lambda: not owner.has_activity)
            if page is not None:
                page.dispose()
                page.close()
                page.deleteLater()
            owner.deleteLater()

    def test_cancel_task_requires_confirmation(self):
        page = self.page()
        tools = page.tools_page
        with patch.object(type(self.service), "has_resume", new_callable=PropertyMock,
                          return_value=True):
            tools.apply_snapshot(self.service.snapshot)
            self.assertEqual(tools.stop_button.text(), "取消任务")
            with patch(
                    "modules.main_pages.packet_capture.crack.wordlist_tools_page.ConfirmDialog.exec",
                    return_value=ConfirmDialog.Rejected), patch.object(
                        self.service, "stop_async") as cancel:
                tools.stop_button.click()
                cancel.assert_not_called()
            with patch(
                    "modules.main_pages.packet_capture.crack.wordlist_tools_page.ConfirmDialog.exec",
                    return_value=ConfirmDialog.Accepted), patch.object(
                        self.service, "stop_async", return_value=True) as cancel:
                tools.stop_button.click()
                cancel.assert_called_once_with()

    def test_cancel_paused_task_deletes_checkpoint_and_keeps_input_list(self):
        self.a.write_bytes(b"password-line\n" * 3000)
        output = self.root / "cancel-resume-out"
        resume_dir = output / (".wordlist-resume-" + "c" * 32)
        request = WordlistRequest(
            "auto", (str(self.a),), str(output), memory_mb=512,
            max_length=64, resume_dir=str(resume_dir),
        )
        cancel_event = Event()
        original_records = wordlist_partition_input.raw_records

        def records(*args):
            for number, row in enumerate(original_records(*args), 1):
                if number == 1200:
                    cancel_event.set()
                yield row

        with patch.object(wordlist_partition_input, "raw_records", records), self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, cancel_event, None)
        self.assertTrue(resume_dir.is_dir())
        self.service.set_preferences(dict(
            operation="auto", inputs=[str(self.a)], output_dir=str(output),
            memory_mb=512, max_length=64, resume_dir=str(resume_dir),
        ))
        self.assertTrue(self.service.stop_async())
        self.wait_for(lambda: not self.service.is_busy)
        self.assertEqual(self.service.snapshot["state"], "cancelled")
        self.assertFalse(self.service.has_resume)
        self.assertFalse(resume_dir.exists())
        restored = [Path(CaptureSettingsManager.conversion_path(value))
                    for value in self.service.preferences["inputs"]]
        self.assertEqual(restored, [self.a])
        self.assertFalse(
            self.manager.load()["crack"]["wordlist_tools"]["resume_dir"])

    def test_cancel_rebuild_and_resident_exit_wait_for_cleanup(self):
        entered, cleanup = Event(), Event()
        threads = []

        def engine(request, cancel, progress):
            threads.append(get_ident())
            progress(dict(phase="test", current=1, total=4, detail="working"))
            entered.set()
            if not cancel.wait(4):
                raise AssertionError("Cancellation never arrived")
            if not cleanup.wait(4):
                raise AssertionError("Cleanup never released")
            raise WordlistCancelled()

        page = self.page()
        runtime = SimpleNamespace(_exiting=False, _cache_exit_started=True, _timer=Mock(), _features=[], _download_service=None,
            _capture_service=None, _crack_service=self.owner, main_window=None, tray_controller=Mock(),
            cache_maintenance=SimpleNamespace(active=False))
        runtime._finish_exit = lambda: ResidentRuntime._finish_exit(runtime)
        activity = []
        self.owner.activityChanged.connect(lambda: activity.append(self.owner.has_activity))
        with patch("modules.crack_services.wordlist_tools_service.run_isolated", side_effect=engine), patch.object(self.app, "quit") as quit_app:
            try:
                page.tools_page.start_button.click()
                self.wait_for(entered.is_set)
                self.assertFalse(self.service.start_async())
                self.assertFalse(self.owner.is_busy)
                self.assertTrue(page.work_page.isEnabled())
                self.assertTrue(page.settings_page.isEnabled())
                self.assertTrue(page.dictionary_page.dict_list.isEnabled())
                runtime._version_checker = None
                runtime._startup_firewall_controller = SimpleNamespace(active=False)
                self.assertEqual(len(ResidentRuntime.idle_blockers(runtime)), 1)
                window = Mock()
                runtime.main_window = window
                runtime.has_features = lambda: False
                runtime.exit_application = Mock()
                runtime.notify_activity_finished = Mock()
                ResidentRuntime.request_hide_main_window(runtime, window)
                window.hide.assert_called_once()
                runtime.exit_application.assert_not_called()
                runtime.main_window = None
                page.dispose()
                rebuilt = self.page()
                self.assertFalse(rebuilt.tools_page.start_button.isEnabled())
                self.assertTrue(rebuilt.tools_page.stop_button.isEnabled())
                ResidentRuntime.exit_application(runtime)
                self.assertTrue(self.owner.has_activity)
                self.assertEqual(self.service.snapshot["state"], "pausing")
                self.assertFalse(rebuilt.tools_page.stop_button.isEnabled())
                quit_app.assert_not_called()
            finally:
                cleanup.set()
                self.wait_for(lambda: not self.owner.has_activity)
            quit_app.assert_called_once()
        self.assertEqual(activity, [True, False])
        self.assertNotEqual(threads[0], get_ident())
        self.assertEqual(self.service.snapshot["state"], "paused")

    def test_size_request_and_start_notification_cancel(self):
        preferences = self.service.preferences
        preferences.update(operation="split", split_mode="size", split_size_mb=7)
        self.service.set_preferences(preferences)
        requests = []

        def engine(request, cancel, progress):
            requests.append(request)
            self.assertTrue(cancel.is_set())
            raise WordlistCancelled()

        self.service.snapshotChanged.connect(lambda snapshot: self.service.stop_async() if snapshot["state"] == "running" else None)
        with patch("modules.crack_services.wordlist_tools_service.run_isolated", side_effect=engine):
            self.assertTrue(self.service.start_async())
            self.wait_for(lambda: not self.owner.has_activity)
        self.assertEqual(requests[0].split_value, 7 * 1024 * 1024)
        self.assertEqual(requests[0].timeout_seconds, 86400)
        self.assertIsInstance(requests[0].inputs, tuple)

    def test_both_reference_lists_delete_clear_busy_and_persist(self):
        """真实按键及按钮只移除引用，保存重开一致，忙时两个入口均不能改动。"""
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton
        page = self.page()
        for tools, service in ((page.tools_page, self.service),
                               (page.conversion_page, self.owner.handshake_conversion)):
            clear = next(button for button in tools.findChildren(QPushButton)
                         if button.property("clearSourceFiles"))
            append = (lambda paths: tools._append_paths("inputs", paths)) if tools is page.tools_page else tools._append_paths
            append([str(self.a), str(self.b)])
            page.tabs.setCurrentWidget(tools)
            self.app.processEvents()
            tools.inputs.setCurrentRow(0)
            tools.inputs.setFocus()
            QTest.keyClick(tools.inputs, Qt.Key_Delete)
            self.assertEqual(tools.inputs.count(), 1)
            self.assertEqual(len(self.manager.load()["crack"][service.store_key]["inputs"]), 1)
            entered = Event()
            def operation(request, cancel, progress, *_):
                progress(dict(phase="working", current=1, total=2, detail="fixture"))
                entered.set()
                if not cancel.wait(4):
                    raise AssertionError("Cancellation not received")
                raise WordlistCancelled()
            with patch("modules.crack_services.wordlist_tools_service.run_isolated", side_effect=operation):
                try:
                    service.start_async(**({"probe": True} if tools is page.conversion_page else {}))
                    self.wait_for(entered.is_set)
                    QTest.keyClick(tools.inputs, Qt.Key_Delete)
                    clear.click()
                    self.assertEqual(tools.inputs.count(), 1)
                finally:
                    service.stop_async()
                    self.wait_for(lambda: not service.is_busy)
            clear.click()
            self.assertEqual(tools.inputs.count(), 0)
            self.assertEqual(self.manager.load()["crack"][service.store_key]["inputs"], [])
            self.assertTrue(self.a.is_file() and self.b.is_file())
        page.dispose()
        rebuilt = self.page()
        self.assertEqual(rebuilt.tools_page.inputs.count(), 0)
        self.assertEqual(rebuilt.conversion_page.inputs.count(), 0)

    def test_pure_merge_mode_persistence_and_initial_progress(self):
        page = self.page()
        tools = page.tools_page
        tools.operation.setCurrentIndex(tools.operation.findData("concatenate"))
        self.assertEqual(tools.operation.currentText(), "合并")
        self.assertEqual(tools.operation.itemText(tools.operation.findData("split")), "拆分")
        self.assertEqual(self.manager.load()["crack"]["wordlist_tools"]["operation"], "concatenate")
        phases = []
        self.service.snapshotChanged.connect(lambda snapshot: phases.append(snapshot["phase"]))
        tools.start_button.click()
        self.assertEqual(phases[0], "合并中")
        self.wait_for(lambda: not self.service.is_busy)
        self.assertGreaterEqual(len(phases), 3)
        self.assertEqual(Path(self.service.snapshot["result"]["files"][0]).read_bytes(), b"Alpha\r\nalpha\n\nAlpha\n")
        page.dispose()
        self.assertEqual(self.page().tools_page.operation.currentData(), "concatenate")

    def test_progress_mailbox_latest_without_waiting_for_gui(self):
        """GUI 不处理事件时后台仍完成，几千次通知只合并最新值。"""
        entered, returned = Event(), Event()
        snapshots = []
        self.service.snapshotChanged.connect(snapshots.append)
        def operation(request, cancel, progress):
            entered.set()
            for index in range(2000):
                progress(dict(phase="test", current=index, total=2000, detail="bounded"))
            returned.set()
            raise WordlistCancelled()
        with patch("modules.crack_services.wordlist_tools_service.run_isolated", side_effect=operation):
            self.service.start_async()
            self.assertTrue(entered.wait(1))
            self.assertTrue(returned.wait(1))
            self.wait_for(lambda: not self.service.is_busy)
        self.assertTrue(returned.is_set())
        self.assertEqual(self.service.snapshot["current"], 1999)
        self.assertLessEqual(len(snapshots), 3)

    def test_progress_mailbox_keeps_all_committed_source_results(self):
        from modules.crack_services.wordlist_tools_service import _WordlistWorker
        worker = _WordlistWorker(None, self.service)
        notifications = []
        worker.progress.connect(lambda owner, payload: notifications.append(owner))
        try:
            for index in range(1000):
                worker._deliver_progress(dict(phase="source", current=index, total=1000,
                                              source_result={"source": index, "files": ()}))
            self.assertEqual(notifications, [worker])
            payload = worker.take_progress()
            self.assertEqual(payload["current"], 999)
            self.assertEqual([row["source"] for row in payload["source_results"]], list(range(1000)))
            self.assertNotIn("source_results", worker.take_progress())
        finally:
            worker.deleteLater()

    def test_failure_and_theme_small_window(self):
        page = self.page()
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            self.app.processEvents()
            self.assertFalse(page.grab().isNull())
            tools = page.tools_page
            self.assertTrue(tools.rect().contains(tools.stop_button.mapTo(tools, tools.stop_button.rect().center())))
            self.assertGreater(tools.scroll_area.verticalScrollBar().maximum(), 0)
        self.a.unlink()
        with self.assertLogs("modules.crack_services.wordlist_tools_service", level="ERROR"):
            page.tools_page.start_button.click()
            self.wait_for(lambda: not self.owner.has_activity)
        self.assertEqual(self.service.snapshot["state"], "failed")
        self.assertIn(repr(str(self.a)), self.service.snapshot["error"])
        self.assertFalse(page.tools_page.open_button.isEnabled())

    def test_modes_instructions_multiselect_drop_and_saved_reopen(self):
        page = self.page()
        tools = page.tools_page
        expected = {"merge": "合并为一份", "auto": "从大到小", "split": "分别拆分"}
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in (self.a, self.b)])
        for mode, instruction in expected.items():
            tools.operation.setCurrentIndex(tools.operation.findData(mode))
            self.assertIn(instruction, tools.rules.text())
            self.assertTrue(tools.operation.toolTip())
            event = Mock()
            event.source.return_value = None
            event.mimeData.return_value = mime
            tools.inputs.dropEvent(event)
            event.accept.assert_called_once()
            self.assertEqual(tools.inputs.count(), 2)
            self.assertEqual(self.manager.load()["crack"]["wordlist_tools"]["operation"], mode)
            self.assertTrue(tools.target_card.isHidden())
            texts = [label.text() for label in tools.input_card.findChildren(QLabel)]
            texts += [tools.rules.text()]
            for text in texts:
                self.assertNotRegex(text, r"\b[AB]\b|差集|difference")
        tools.operation.setCurrentIndex(tools.operation.findData("auto"))
        page.dispose()
        rebuilt = self.page()
        self.assertEqual(rebuilt.tools_page.operation.currentData(), "auto")
        self.assertEqual(rebuilt.tools_page.inputs.count(), 2)
        with patch("modules.main_pages.packet_capture.crack.wordlist_tools_page.QFileDialog.getOpenFileNames",
                   return_value=([str(self.a), str(self.b)], "")):
            rebuilt.tools_page._choose_inputs("inputs")
        self.assertEqual(rebuilt.tools_page.inputs.count(), 2)

    @contextmanager
    def fake_cracking(self, factory=None):
        """保留真实服务、队列及执行器，只替换外部进程和查询边界。"""
        exe = self.root / "fake.exe"
        source = self.root / "input.22000"
        exe.write_bytes(b"fixture")
        source.write_bytes(b"fixture")
        self.owner.work_dir = lambda: self.root
        self.owner.snapshot = replace(self.owner.snapshot, targets=(CrackTarget(
            hash_file=str(source), source="fixture.cap", selected=True),))
        options = dict(hashcat_path=str(exe), compute_mode="gpu", after_action="none",
                       dictionaries=[dict(path=str(self.a), enabled=True)])
        processes = []
        def spawn(*args, **kwargs):
            process = factory() if factory else FakeProcess(hold=True)
            processes.append(process)
            return process
        with ExitStack() as stack:
            stack.enter_context(patch("modules.crack_services.hashcat_runner.subprocess_creationflags", return_value=0))
            stack.enter_context(patch("modules.crack_services.hashcat_runner.is_windows", return_value=False))
            stack.enter_context(patch.object(HashcatRunner, "EXIT_TIMEOUT", 0.02))
            stack.enter_context(patch("modules.crack_services.hashcat_runner.subprocess.Popen", side_effect=spawn))
            stack.enter_context(patch("modules.crack_services.hashcat_runner.capture_process",
                                      return_value=subprocess.CompletedProcess([], 0, b"")))
            try:
                yield options, processes
            finally:
                self.owner.stop_async()
                self.wait_for(lambda: not self.owner.is_busy)

    def test_real_crack_overlap_independent_stop_and_rebuild(self):
        from modules.crack_services.wordlist_operations import run_wordlist_operation
        entered, release = Event(), Event()
        def engine(request, cancel, progress):
            entered.set()
            if not release.wait(4):
                raise AssertionError("Tool release timed out")
            return run_wordlist_operation(request, cancel, progress)
        with self.fake_cracking() as (options, processes), patch(
                "modules.crack_services.wordlist_tools_service.run_isolated", side_effect=engine):
            self.assertTrue(self.owner.start_async(options))
            self.wait_for(lambda: bool(processes))
            page = self.page()
            self.assertTrue(page.tools_page.start_button.isEnabled())
            self.assertTrue(page.tools_page._append_paths("inputs", [str(self.b)]))
            try:
                page.tools_page.start_button.click()
                self.wait_for(entered.is_set)
                self.assertTrue(self.owner.is_busy and self.service.is_busy)
                crack_worker, tools_worker = self.owner._worker, self.service._worker
                self.assertFalse(self.service.start_async())
                self.assertFalse(self.owner.start_async(options))
                page.dispose()
                rebuilt = self.page()
                self.assertTrue(rebuilt.work_page.isEnabled())
                self.assertTrue(rebuilt.settings_page.isEnabled())
                rebuilt.tools_page.stop_button.click()
                self.assertTrue(tools_worker.cancel.is_set())
                self.assertFalse(crack_worker._cancel.is_set())
                self.assertIsNone(processes[0].poll())
            finally:
                release.set()
                self.wait_for(lambda: not self.service.is_busy)
            self.assertTrue(self.owner.is_busy)
            self.assertEqual(self.service.snapshot["state"], "cancelled")
            entered.clear()
            release.clear()
            try:
                self.assertTrue(self.service.start_async())
                self.wait_for(entered.is_set)
                self.assertTrue(self.owner.stop_async())
                self.wait_for(lambda: not self.owner.is_busy)
                self.assertTrue(self.service.is_busy)
                self.assertFalse(self.service._worker.cancel.is_set())
                self.assertTrue(self.owner.has_activity)
                self.assertFalse(self.owner.stop_async())
            finally:
                release.set()
                self.wait_for(lambda: not self.service.is_busy)
            self.assertEqual(self.service.snapshot["state"], "completed")
            self.assertTrue(processes[0].killed)

    def test_tools_first_allows_cracking_and_skips_power_action(self):
        entered, release = Event(), Event()
        def engine(request, cancel, progress):
            entered.set()
            if not release.wait(4):
                raise AssertionError("Tool release timed out")
            raise WordlistCancelled()
        messages = []
        self.owner.messageGenerated.connect(lambda text, level: messages.append(text))
        with self.fake_cracking(lambda: FakeProcess()) as (options, processes), patch(
                "modules.crack_services.wordlist_tools_service.run_isolated", side_effect=engine):
            try:
                self.assertTrue(self.service.start_async())
                self.wait_for(entered.is_set)
                self.assertFalse(self.owner.is_busy)
                options["after_action"] = "shutdown"
                with patch.object(self.owner, "_start_background") as background:
                    self.assertTrue(self.owner.start_async(options))
                    self.wait_for(lambda: not self.owner.is_busy)
                    background.assert_not_called()
                self.assertTrue(any("电源动作已跳过" in text for text in messages))
                self.assertFalse(self.service._worker.cancel.is_set())
            finally:
                release.set()
                self.wait_for(lambda: not self.service.is_busy)

    def test_simultaneous_exit_waits_for_both_cleanup_orders(self):
        for tools_first in (True, False):
            with self.subTest(tools_first=tools_first):
                tools_entered, tools_cleanup = Event(), Event()
                crack_stopping, crack_cleanup = Event(), Event()
                class HeldProcess(FakeProcess):
                    def __init__(self):
                        super().__init__(hold=True)
                    def kill(self):
                        crack_stopping.set()
                        if not crack_cleanup.wait(4):
                            raise AssertionError("Crack cleanup timed out")
                        super().kill()
                def engine(request, cancel, progress):
                    tools_entered.set()
                    if not cancel.wait(4) or not tools_cleanup.wait(4):
                        raise AssertionError("Tools cleanup timed out")
                    raise WordlistCancelled()
                # 每轮是一个独立应用生命周期，重新拥有两个服务槽。
                if self.owner._shutting_down:
                    self.owner.deleteLater()
                    self.owner = CrackService()
                    self.service = self.owner.wordlist_tools
                    self.service.set_preferences(dict(inputs=[str(self.a)], output_dir=str(self.root / "out")))
                runtime = SimpleNamespace(_exiting=False, _timer=Mock(), _features=[], _download_service=None,
                    _capture_service=None, _crack_service=self.owner, main_window=None, tray_controller=Mock())
                runtime._finish_exit = lambda: ResidentRuntime._finish_exit(runtime)
                with self.fake_cracking(HeldProcess) as (options, processes), patch(
                        "modules.crack_services.wordlist_tools_service.run_isolated", side_effect=engine), patch.object(self.app, "quit") as quit_app:
                    try:
                        self.assertTrue(self.owner.start_async(options))
                        self.wait_for(lambda: bool(processes))
                        self.assertTrue(self.service.start_async())
                        self.wait_for(tools_entered.is_set)
                        ResidentRuntime.exit_application(runtime)
                        self.wait_for(crack_stopping.is_set)
                        self.assertTrue(self.service._worker.cancel.is_set())
                        self.assertTrue(self.owner._worker._cancel.is_set())
                        self.assertFalse(self.owner.start_async(options))
                        self.assertFalse(self.service.start_async())
                        quit_app.assert_not_called()
                        (tools_cleanup if tools_first else crack_cleanup).set()
                        self.wait_for(lambda: not (self.service.is_busy if tools_first else self.owner.is_busy))
                        self.assertTrue(self.owner.has_activity)
                        quit_app.assert_not_called()
                    finally:
                        tools_cleanup.set()
                        crack_cleanup.set()
                        self.wait_for(lambda: not self.owner.has_activity)
                    quit_app.assert_called_once()


if __name__ == "__main__":
    unittest.main()
