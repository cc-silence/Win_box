"""转换页面、真实进程与常驻退出的离屏验收，仅使用临时合成数据。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QPalette
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton

from modules.config_manager import BASE_DIR
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.crack_service import CrackService
from modules.crack_services.handshake_conversion import ConversionRequest, run_conversion
from modules.crack_services.test_handshake_conversion import beacon, classic, packets
from modules.crack_services.wordlist_operations import WordlistCancelled
from modules.desktop_shell.resident_runtime import ResidentRuntime
from .conversion_page import ConversionPage


class ConversionUiTests(unittest.TestCase):
    """真实 Qt 事件循环验证，配置全部重定向到临时目录。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.owner = CrackService()
        self.owner.configure_state(self.manager)
        self.service = self.owner.handshake_conversion
        self.source = self.root / "input.pcap"
        self.source.write_bytes(classic(packets(False)))
        self.service.set_preferences(dict(inputs=[str(self.source)], output_dir=str(self.root / "out")))
        self.pages = []

    def tearDown(self):
        self.owner.shutdown()
        self.wait(lambda: not self.owner.has_activity)
        for page in self.pages:
            page.dispose()
            page.close()
            page.deleteLater()
        self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        self.tmp.cleanup()

    def wait(self, predicate):
        deadline = time.monotonic() + 10
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertTrue(predicate(), "conversion worker did not complete")

    def page(self):
        page = ConversionPage(self.owner)
        self.pages.append(page)
        page.resize(760, 540)
        page.show()
        self.app.processEvents()
        return page

    def probe(self):
        self.assertTrue(self.service.start_async(probe=True))
        self.wait(lambda: not self.service.is_busy)
        self.assertEqual(self.service.snapshot["state"], "completed", self.service.snapshot)

    def test_format_panel_width_follows_four_buttons(self):
        from types import SimpleNamespace
        from ..capture_page_styles import CapturePageStyleManager
        page = self.page()
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            page.resize(1200, 700)
            page.splitter.setSizes([950, 250])
            for _ in range(3):
                self.app.processEvents()
            margins = page.format_card.layout().contentsMargins()
            frame = page.format_card.contentsMargins()
            needed = page._format_actions.minimumSize().width() + margins.left() + margins.right() + frame.left() + frame.right()
            self.assertEqual(page.format_card.width(), needed)
            buttons = (page.probe_button, page.start_button, page.stop_button, page.open_button)
            for left, right in zip(buttons, buttons[1:]):
                self.assertLess(left.geometry().right(), right.x())
            self.assertEqual(page.input_card.y(), page.format_card.y())
            self.assertEqual(page.input_card.height(), page.format_card.height())

    def test_restored_parent_format_buttons_keep_actual_text_contents(self):
        """实际父页面恢复偏置比例后，主题缩放不能压缩按钮文字和样式内边距。"""
        from PySide6.QtWidgets import QStyle, QStyleOptionButton
        from modules.capture_services.capture_service import CaptureService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from modules.ui_scale_manager import UiScaleManager

        self.service.set_preferences(dict(self.service.preferences, splitter_sizes=[900, 100]))
        capture = CaptureService()
        self.addCleanup(capture.deleteLater)
        page = PacketCapturePage(capture, settings_manager=self.manager, crack_service=self.owner)
        self.pages.append(page)
        page.tabs.setCurrentIndex(1)
        tools = page.crack_tab.conversion_page
        page.crack_tab.tabs.setCurrentWidget(tools)
        page.show()
        saved = self.service.preferences
        buttons = (tools.probe_button, tools.start_button, tools.stop_button, tools.open_button)
        for scale in (100, 125, 150, 100):
            # 模拟此前计算留下的过窄硬上限，生产缩放入口必须同步修正。
            tools.format_card.setFixedWidth(240)
            page.scale_manager = UiScaleManager(scale)
            page.apply_scale()
            self.assertGreater(tools.format_card.minimumWidth(), 240)
            for light in (False, True):
                page.set_light_theme(light, force=True)
                card_width = tools.format_card.minimumWidth()
                for width in (1240, 760, 640):
                    for ratio in ([900, 100], [100, 900]):
                        with self.subTest(scale=scale, light=light, width=width, ratio=ratio):
                            page.resize(width, 760)
                            tools.splitter.setSizes(ratio)
                            for _ in range(3):
                                self.app.processEvents()
                            self.assertFalse(page.grab().isNull())
                            if width == 1240 and ratio == [900, 100]:
                                print('Conversion metrics', scale, light, width,
                                      'cards', tools.input_card.width(), tools.format_card.width(),
                                      'buttons', [b.width() for b in buttons])
                            self.assertEqual(tools.format_card.width(), card_width)
                            self.assertEqual(tools.inputs.minimumWidth(), 0)
                            needed = 0
                            for button in buttons:
                                option = QStyleOptionButton()
                                button.initStyleOption(option)
                                contents = button.style().subElementRect(QStyle.SE_PushButtonContents, option, button)
                                text_width = button.fontMetrics().size(Qt.TextShowMnemonic, button.text()).width()
                                self.assertGreaterEqual(contents.width(), text_width)
                                self.assertGreaterEqual(button.width(), button.sizeHint().width())
                                needed += max(button.sizeHint().width(), text_width + button.width() - contents.width())
                                self.assertTrue(tools.format_card.rect().contains(button.geometry()))
                            margins = tools.format_card.layout().contentsMargins()
                            needed += 3 * tools._format_actions.spacing() + margins.left() + margins.right()
                            self.assertGreaterEqual(tools.format_card.width(), needed)
                            self.assertGreaterEqual(tools.format_card.minimumWidth(), needed)
                            self.assertEqual(len({button.y() for button in buttons}), 1)
                            if tools.content.width() > tools.scroll.viewport().width():
                                self.assertGreater(tools.scroll.horizontalScrollBar().maximum(), 0)
                                tools.scroll.ensureWidgetVisible(tools.open_button, 0, 0)
                                self.app.processEvents()
                                self.assertTrue(tools.scroll.viewport().rect().contains(
                                    tools.open_button.mapTo(tools.scroll.viewport(), tools.open_button.rect().center())))
                            self.assertEqual(tools.input_panel.handle.height(), 7)
        page.resize(1240, 760)
        tools.splitter.setSizes([900, 100])
        for _ in range(3):
            self.app.processEvents()
        before = tools.input_card.width(), tools.format_card.width()
        page.resize(1420, 760)
        for _ in range(3):
            self.app.processEvents()
        self.assertGreater(tools.input_card.width(), before[0])
        self.assertEqual(tools.format_card.width(), before[1])
        tools.input_panel.set_panel_height(240)
        for scale in (150, 100):
            page.scale_manager = UiScaleManager(scale)
            page.apply_scale()
            self.app.processEvents()
            self.assertEqual(tools.inputs.height(), 240)
            self.assertEqual(tools.input_panel.panel_height, 240)
        self.assertEqual(self.service.preferences, saved)

    def test_real_page_probe_multiformat_process_and_responsive_event_loop(self):
        self.source.write_bytes(classic([beacon()] * 100000 + packets(False)))
        page = self.page()
        self.assertTrue(page.start_button.isEnabled())
        stamps = []
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: stamps.append(time.monotonic()))
        timer.start()
        try:
            page.probe_button.click()
            self.wait(lambda: not self.service.is_busy)
            self.assertTrue(page.start_button.isEnabled(), self.service.snapshot)
            self.assertFalse(page.formats["pcapng"].isEnabled())
            page.formats["hccapx"].setChecked(True)
            page.formats["pcap"].setChecked(True)
            page.start_button.click()
            self.wait(lambda: not self.service.is_busy)
        finally:
            timer.stop()
        result = self.service.snapshot["result"]
        self.assertEqual(self.service.snapshot["state"], "completed", self.service.snapshot)
        self.assertEqual(len(result["files"]), 3)
        self.assertNotEqual(result["worker_pid"], os.getpid())
        self.assertGreater(len(stamps), 3)
        maximum = max(b - a for a, b in zip(stamps, stamps[1:]))
        print(f"Conversion Qt heartbeat: {len(stamps)} events, max gap {maximum:.3f}s")
        self.assertLess(maximum, 0.5)
        self.assertEqual(self.manager.load()["crack"]["handshake_conversion"]["formats"], ["22000", "hccapx", "pcap"])
        with patch("modules.main_pages.packet_capture.crack.conversion_page.QDesktopServices.openUrl", return_value=True) as opened:
            page.open_button.click()
            self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), self.root / "out")

    def test_preflight_union_allows_mixed_inputs_and_invalidates_changed_list(self):
        line = "WPA*01*" + "12" * 16 + "*021122334455*0266778899aa*74657374***\n"
        pmkid = self.root / "pmkid.22000"
        pmkid.write_text(line, encoding="ascii")
        self.service.set_preferences(dict(inputs=[str(self.source), str(pmkid)], output_dir=str(self.root / "out"), formats=["hccapx"]))
        self.probe()
        self.assertTrue(self.service.capabilities["22000"])
        self.assertTrue(self.service.capabilities["hccapx"])
        page = self.page()
        self.assertTrue(page.formats["hccapx"].isChecked())
        self.assertTrue(page.formats["pcap"].isEnabled())
        self.assertTrue(page.formats["cap"].isEnabled())
        self.service.set_preferences(dict(self.service.preferences, formats=["cap"]))
        self.assertTrue(self.service.start_async())
        self.wait(lambda: not self.service.is_busy)
        self.assertEqual(len(self.service.snapshot["result"]["files"]), 1)
        self.assertEqual(self.service.snapshot["state"], "partial")
        page.inputs.item(1).setSelected(True)
        page.remove_button.click()
        self.assertEqual(page.collect_preferences()["inputs"], [str(self.source)])
        self.assertTrue(pmkid.is_file())
        self.assertIsNone(self.service.capabilities)
        page.formats["22000"].setChecked(True)
        self.assertTrue(page.start_button.isEnabled())

    def test_merge_replace_naming_tooltips_and_unique_file_summary(self):
        page = self.page()
        self.assertIn("同名结果文件替换", page.start_button.toolTip())
        self.assertIn("同名目录合并", page.output_dir.toolTip())
        second = self.root / "other" / self.source.name
        second.parent.mkdir()
        second.write_bytes(self.source.read_bytes())
        self.service.set_preferences(dict(self.service.preferences, inputs=[str(self.source), str(second)], formats=["cap", "pcap"]))
        self.assertTrue(self.service.start_async())
        self.wait(lambda: not self.service.is_busy)
        result = self.service.snapshot["result"]
        self.assertEqual(result["state"], "completed")
        self.assertEqual(len(result["files"]), 2)
        self.assertEqual({Path(p).parent.name for p in result["files"]}, {"input"})
        self.assertIn("已输出 2 个来源，共 2 文件", self.service.snapshot["detail"])
        self.assertEqual(len(list((self.root / "out" / "input").iterdir())), 2)

    def test_source_changes_after_probe_partial_result_retained(self):
        other = self.root / "other.pcap"
        other.write_bytes(self.source.read_bytes())
        self.service.set_preferences(dict(inputs=[str(self.source), str(other)], output_dir=str(self.root / "out")))
        self.probe()
        other.write_bytes(b"bad")
        self.assertTrue(self.service.start_async())
        self.wait(lambda: not self.service.is_busy)
        snapshot = self.service.snapshot
        self.assertEqual(snapshot["state"], "partial", snapshot)
        self.assertEqual(len(snapshot["result"]["files"]), 1)
        self.assertTrue(Path(snapshot["result"]["files"][0]).is_file())

    def test_preferences_portable_no_32_cap_picker_cancel_and_rebuild(self):
        paths = [str(BASE_DIR / f"input-{i}.pcap") for i in range(40)]
        data = CaptureSettingsManager.normalize_handshake_conversion(dict(inputs=paths, formats=["pcap", "fake"], splitter_sizes=[420, 280]))
        self.assertEqual(len(data["inputs"]), 40)
        self.assertTrue(all(p.startswith("{APP_DIR}") for p in data["inputs"]))
        self.assertEqual(data["formats"], ["pcap"])
        page = self.page()
        with patch("modules.main_pages.packet_capture.crack.conversion_page.QFileDialog.getExistingDirectory", return_value=""):
            before = self.service.preferences
            page.output_button.click()
            self.assertEqual(self.service.preferences, before)
        with patch("modules.main_pages.packet_capture.crack.conversion_page.QFileDialog.getOpenFileNames", return_value=([], "")):
            page.add_button.click()
            self.assertEqual(self.service.preferences, before)
        page.splitter.setSizes([420, 280])
        page._save_layout()
        saved = self.manager.load()["crack"]["handshake_conversion"]
        page.dispose()
        rebuilt = self.page()
        self.assertEqual(rebuilt.collect_preferences()["inputs"], [str(self.source)])
        self.assertEqual(self.service.preferences, saved)

    def test_actual_multi_url_drop_and_multiselect_dialog_save_reload(self):
        page = self.page()
        second = self.root / "file with spaces.cap"
        second.write_bytes(self.source.read_bytes())
        page.inputs.selectAll()
        page.remove_button.click()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in (self.source, second)])
        viewport = page.inputs.viewport()
        enter = QDragEnterEvent(QPoint(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(viewport, enter)
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(viewport, drop)
        self.assertTrue(drop.isAccepted())
        self.assertEqual(page.collect_preferences()["inputs"], [str(self.source), str(second)])
        self.assertEqual(page.inputs.item(1).text(), second.name)
        self.assertEqual(page.inputs.item(1).toolTip(), str(second))
        with patch("modules.main_pages.packet_capture.crack.conversion_page.QFileDialog.getOpenFileNames",
                   return_value=([str(second), str(self.source)], "")) as picker:
            page.add_button.click()
            self.assertIn("*.cap", picker.call_args.args[3])
        self.assertEqual(len(page.collect_preferences()["inputs"]), 2)
        saved = CaptureSettingsManager(self.manager.path).load()["crack"]["handshake_conversion"]
        self.assertEqual(saved, self.service.preferences)
        mime.setUrls([QUrl("https://example.invalid/file.pcap")])
        enter = QDragEnterEvent(QPoint(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(viewport, enter)
        self.assertFalse(enter.isAccepted())
        self.assertEqual(len(page.collect_preferences()["inputs"]), 2)
        with patch.object(self.service, "start_async", wraps=self.service.start_async) as start:
            page.probe_button.click()
            start.assert_called_once_with(probe=True)
            self.wait(lambda: not self.service.is_busy)
        self.assertEqual(self.service.snapshot["state"], "completed")
        self.assertTrue(page.formats["cap"].isEnabled())
        self.assertIn("CAP", page.formats["cap"].text())
        page.formats["22000"].setChecked(False)
        page.formats["cap"].setChecked(True)
        page.formats["pcap"].setChecked(True)
        saved = CaptureSettingsManager(self.manager.path).load()["crack"]["handshake_conversion"]
        self.assertEqual(saved["formats"], ["cap", "pcap"])
        with patch.object(self.service, "start_async", wraps=self.service.start_async) as start:
            page.start_button.click()
            start.assert_called_once_with(probe=False)
        self.wait(lambda: not self.service.is_busy)
        result = self.service.snapshot["result"]
        self.assertEqual(self.service.snapshot["state"], "completed", self.service.snapshot)
        self.assertEqual(len(result["files"]), 4)
        with patch("modules.main_pages.packet_capture.crack.conversion_page.QDesktopServices.openUrl", return_value=True) as opened:
            page.open_button.click()
            opened.assert_called_once_with(QUrl.fromLocalFile(str(self.root / "out")))
        for path in (Path(p) for p in result["files"] if p.endswith(".cap")):
            self.assertEqual(path.read_bytes(), self.source.read_bytes())
            self.assertEqual(path.read_bytes(), path.with_suffix(".pcap").read_bytes())
        page.dispose()
        rebuilt = self.page()
        self.assertTrue(rebuilt.formats["cap"].isChecked())
        self.assertTrue(rebuilt.formats["pcap"].isChecked())

    def test_full_factory_theme_zoom_small_window_and_tab_save(self):
        from modules.capture_services.capture_service import CaptureService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        capture = CaptureService()
        self.addCleanup(capture.deleteLater)
        with patch.object(PacketCapturePage, "_save_info_font_delta") as save_zoom:
            page = PacketCapturePage(capture, settings_manager=self.manager, crack_service=self.owner)
            self.pages.append(page)
            page.tabs.setCurrentIndex(1)
            index = page.crack_tab.tabs.indexOf(page.crack_tab.conversion_page)
            with patch.object(self.manager, "save_crack_navigation", wraps=self.manager.save_crack_navigation) as saved:
                page.crack_tab.tabs.setCurrentIndex(index)
                saved.assert_not_called()
            self.assertEqual(page.crack_tab.tabs.tabText(index), "握手包格式转换")
            self.assertEqual(page.settings["crack"]["last_tab"], "conversion")
            tools = page.crack_tab.conversion_page
            self.assertIs(tools.info_panel, page.conversion_info_panel)
            reference = page.crack_tab.tools_page
            for light, width in ((None, 760), (True, 760), (False, 1100), (True, 640), (False, 640)):
                page.resize(width, 540)
                page.show()
                if light is not None:
                    page.set_light_theme(light, force=True)
                self.app.processEvents()
                self.assertEqual(tools.info_panel._light_theme, bool(light))
                self.assertFalse(page.grab().isNull())
                self.assertTrue(tools.rect().contains(tools.stop_button.mapTo(tools, tools.stop_button.rect().center())))
                # 对照真实父页面下的字典页，检查实际绘制而非只检查 QSS 字符串。
                page.crack_tab.tabs.setCurrentWidget(reference)
                self.app.processEvents()
                reference_pixel = reference.inputs.viewport().grab().toImage().pixelColor(8, 70)
                reference_button = reference.input_card.findChild(QPushButton, "downloadActionButton")
                button_pixel = reference_button.grab().toImage().pixelColor(8, 8)
                page.crack_tab.tabs.setCurrentWidget(tools)
                self.app.processEvents()
                self.assertEqual(tools.inputs.objectName(), reference.inputs.objectName())
                self.assertEqual(tools.inputs.viewport().grab().toImage().pixelColor(8, 70), reference_pixel)
                self.assertNotEqual(reference_pixel.name(), "#ffffff")
                self.assertEqual(tools.add_button.grab().toImage().pixelColor(8, 8), button_pixel)
                for role in (QPalette.Base, QPalette.Text):
                    self.assertEqual(tools.inputs.palette().color(role), reference.inputs.palette().color(role))
                    self.assertEqual(tools.output_dir.palette().color(role), reference.output_dir.palette().color(role))
                    self.assertEqual(tools.info_panel.info_box.palette().color(role), reference.info_panel.info_box.palette().color(role))
                self.assertEqual(tools.scroll.viewport().palette(), reference.scroll_area.viewport().palette())
                for button in (tools.add_button, tools.remove_button, tools.probe_button, tools.start_button, tools.stop_button, tools.open_button):
                    self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 12)
                    self.assertGreaterEqual(button.height(), button.fontMetrics().height() + 4)
                self.assertEqual(tools.add_button.y(), tools.remove_button.y())
                sources = tools.input_card.findChildren(QPushButton)
                self.assertEqual(len(sources), 3)
                self.assertIs(tools.input_panel.parentWidget(), tools.input_card)
                for button in sources:
                    self.assertIs(button.parentWidget(), tools.input_card)
                    self.assertTrue(tools.input_card.rect().contains(button.geometry()))
                    self.assertGreater(button.y(), tools.input_panel.geometry().bottom())
                operations = (tools.probe_button, tools.start_button, tools.stop_button, tools.open_button)
                self.assertEqual(set(tools.format_card.findChildren(QPushButton)), set(operations))
                for button in operations:
                    self.assertIs(button.parentWidget(), tools.format_card)
                    self.assertTrue(tools.format_card.rect().contains(button.geometry()))
                    self.assertGreater(button.y(), tools.capability.geometry().bottom())
                check = QCheckBox("reference", reference.input_card)
                check.ensurePolished()
                self.assertEqual(tools.formats["cap"].palette().color(QPalette.Disabled, QPalette.WindowText),
                                 check.palette().color(QPalette.Disabled, QPalette.WindowText))
                check.deleteLater()
            tools.inputs.selectAll()
            tools.remove_button.click()
            self.assertEqual(tools.inputs.count(), 0)
            with patch("modules.main_pages.packet_capture.crack.conversion_page.QFileDialog.getOpenFileNames",
                       return_value=([str(self.source)], "")):
                tools.add_button.click()
            self.assertEqual(tools.inputs.count(), 1)
            next(button for button in sources if button.property("clearSourceFiles")).click()
            self.assertEqual(tools.inputs.count(), 0)
            self.assertTrue(self.source.is_file())
            before = tools.info_panel.info_box.font().pointSize()
            tools.info_panel.zoom_in_btn.click()
            self.assertEqual(tools.info_panel.info_box.font().pointSize(), before + 1)
            save_zoom.assert_called_once()
            scale = SimpleNamespace(font_pt=lambda offset=0: 14 + offset, px=lambda value: round(value * 1.4))
            page.scale_manager = scale
            page.apply_scale()
            self.assertIs(tools.info_panel._scale_manager, scale)
            self.assertEqual(tools.info_panel.info_box.font().pointSize(), 14 + tools.info_panel._info_font_delta)
            page.dispose()
            self.pages.remove(page)
            page.close()
            page.deleteLater()
            self.assertEqual(CaptureSettingsManager(self.manager.path).load()["crack"]["last_tab"], "conversion")

    def test_shared_source_buttons_theme_and_scale(self):
        """真实父页面切换主题和缩放后，两列表的按钮尺寸及绘制仍一致。"""
        from modules.capture_services.capture_service import CaptureService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from modules.ui_scale_manager import UiScaleManager

        capture = CaptureService()
        self.addCleanup(capture.deleteLater)
        page = PacketCapturePage(capture, settings_manager=self.manager, crack_service=self.owner)
        self.pages.append(page)
        page.resize(1100, 700)
        page.tabs.setCurrentIndex(1)
        page.show()
        for scale in (100, 125, 150, 100):
            page.scale_manager = UiScaleManager(scale)
            page.apply_scale()
            for light in (False, True):
                page.set_light_theme(light, force=True)
                for tools in (page.crack_tab.tools_page, page.crack_tab.conversion_page):
                    with self.subTest(scale=scale, light=light, page=type(tools).__name__):
                        page.crack_tab.tabs.setCurrentWidget(tools)
                        self.app.processEvents()
                        clear = next(button for button in tools.findChildren(QPushButton)
                                     if button.property("clearSourceFiles"))
                        buttons = clear.parentWidget().findChildren(QPushButton, "downloadActionButton")
                        self.assertEqual(len(buttons), 3)
                        self.assertIn(clear, buttons)
                        if isinstance(tools, ConversionPage):
                            for button in (tools.probe_button, tools.start_button, tools.stop_button, tools.open_button):
                                self.assertIs(button.parentWidget(), tools.format_card)
                                self.assertTrue(tools.format_card.rect().contains(button.geometry()))
                                self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 12)
                                self.assertGreaterEqual(button.height(), button.fontMetrics().height() + 4)
                        expected_color = "#eef6ff" if light else "#24282e"
                        for button in buttons:
                            self.assertEqual(button.size(), clear.size())
                            self.assertEqual(button.font(), clear.font())
                            self.assertEqual(button.font().pointSize(), page.scale_manager.font_pt())
                            self.assertEqual(button._light_theme, light)
                            self.assertGreaterEqual(button.height(), button.fontMetrics().height() + 4)
                            self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 12)
                            self.assertEqual(button.grab().toImage().pixelColor(8, 8).name(), expected_color)

    def test_default_parent_layout_fills_height_and_scrolls_without_clipping(self):
        """默认实际父页面的单行操作、底部位置及小窗口滚动范围。"""
        from modules.capture_services.capture_service import CaptureService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        capture = CaptureService()
        self.addCleanup(capture.deleteLater)
        page = PacketCapturePage(capture, settings_manager=self.manager, crack_service=self.owner)
        self.pages.append(page)
        page.tabs.setCurrentIndex(1)
        tools = page.crack_tab.conversion_page
        page.crack_tab.tabs.setCurrentWidget(tools)
        for light in (False, True):
            page.set_light_theme(light, force=True)
            for width, height in ((1100, 760), (1100, 650), (760, 540), (640, 400)):
                page.resize(width, height)
                page.show()
                for _ in range(3):
                    self.app.processEvents()
                operations = (tools.probe_button, tools.start_button, tools.stop_button, tools.open_button)
                self.assertEqual(len({b.y() for b in operations}), 1)
                self.assertTrue(all(tools.format_card.rect().contains(b.geometry()) for b in operations))
                self.assertGreaterEqual(tools.format_card.width(), sum(b.sizeHint().width() for b in operations) + 24 + 28)
                self.assertGreaterEqual(tools.input_card.width(), 250)
                self.assertTrue(tools.status.isHidden())
                self.assertEqual(tools.status.text(), "")
                self.assertIsNone(tools.collect_preferences()["input_table_height"])
                if width == 1100:
                    self.assertEqual(tools.scroll.verticalScrollBar().maximum(), 0)
                    gap = tools.scroll.viewport().height() - tools.output_card.geometry().bottom() - 1
                    self.assertLessEqual(abs(gap), 8)
                    self.assertGreater(tools.inputs.height(), 240)
                else:
                    self.assertGreater(tools.scroll.horizontalScrollBar().maximum(), 0)
                    tools.scroll.ensureWidgetVisible(tools.open_button)
                    self.app.processEvents()
                    self.assertTrue(tools.scroll.viewport().rect().contains(tools.open_button.mapTo(tools.scroll.viewport(), tools.open_button.rect().center())))
                print('Conversion layout', light, width, height, 'cards', tools.input_card.width(), tools.format_card.width(), 'list', tools.inputs.height())

    def test_auto_height_drag_persists_and_idle_progress_remains_visible(self):
        """真实鼠标拖动从当前填充高度起算，重开与缩放不覆盖偏好。"""
        from PySide6.QtGui import QMouseEvent
        page = self.page()
        page.resize(1100, 760)
        self.app.processEvents()
        panel = page.input_panel
        height = panel.view.height()
        handle = panel.handle
        point = QPointF(handle.rect().center())
        global_point = QPointF(handle.mapToGlobal(handle.rect().center()))
        before = self.service.preferences
        self.app.sendEvent(handle, QMouseEvent(QEvent.MouseButtonPress, point, global_point, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        self.app.sendEvent(handle, QMouseEvent(QEvent.MouseMove, point, global_point + QPointF(0, 30), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        self.app.sendEvent(handle, QEvent(QEvent.UngrabMouse))
        self.assertIsNone(panel.panel_height)
        self.assertEqual(self.service.preferences, before)
        self.app.processEvents()
        for kind, delta, button, buttons in ((QEvent.MouseButtonPress, 0, Qt.LeftButton, Qt.LeftButton),
                                           (QEvent.MouseMove, 60, Qt.NoButton, Qt.LeftButton),
                                           (QEvent.MouseButtonRelease, 60, Qt.LeftButton, Qt.NoButton)):
            event = QMouseEvent(kind, point, global_point + QPointF(0, delta), button, buttons, Qt.NoModifier)
            self.app.sendEvent(handle, event)
        self.assertEqual(panel.panel_height, height + 60)
        self.assertEqual(self.manager.load()["crack"]["handshake_conversion"]["input_table_height"], height + 60)
        page.hide()
        page.resize(640, 400)
        page._save()
        rebuilt = self.page()
        self.assertEqual(rebuilt.input_panel.panel_height, height + 60)
        self.assertGreaterEqual(rebuilt.inputs.height(), height + 60)
        # 旧配置中的数字包括 240 均是明确偏好，不被新默认覆盖。
        self.service.set_preferences(dict(self.service.preferences, input_table_height=240))
        explicit = self.page()
        explicit.resize(1100, 760)
        self.app.processEvents()
        self.assertGreaterEqual(explicit.inputs.height(), 240)
        self.service._worker = SimpleNamespace()
        try:
            rebuilt.apply_snapshot(dict(self.service.snapshot, state="running", phase="检查中", detail="读取来源", current=1, total=2))
            self.assertFalse(rebuilt.status.isHidden())
            self.assertFalse(rebuilt.progress.isHidden())
        finally:
            self.service._worker = None

    def test_partial_preflight_enables_conversion_and_reports_warnings(self):
        self.source.write_bytes(self.source.read_bytes() + b"tail")
        page = self.page()
        page.probe_button.click()
        self.wait(lambda: not self.service.is_busy)
        self.assertEqual(self.service.snapshot["state"], "partial")
        self.assertTrue(self.service.capabilities["22000"])
        self.assertTrue(page.start_button.isEnabled())
        page.start_button.click()
        self.wait(lambda: not self.service.is_busy)
        self.assertEqual(self.service.snapshot["state"], "partial")
        self.assertTrue(self.service.snapshot["result"]["files"])
        self.assertIn("已输出 1 个来源，共 1 文件", page.status.text())
        self.assertIn("其中 1 来源有警告", page.status.text())
        self.assertIn("跳过 1 条", page.info_panel.info_box.toPlainText())

    def test_dispose_rebuild_independent_dictionary_stop_and_async_exit(self):
        from modules.crack_services.wordlist_operations import run_wordlist_operation
        wordlist = self.root / "words.txt"
        wordlist.write_bytes(b"a\na\nb\n")
        self.owner.wordlist_tools.set_preferences(dict(inputs=[str(wordlist)], output_dir=str(self.root / "dict-out")))
        releases = {"conversion": Event(), "dictionary": Event()}
        entered = {"conversion": Event(), "dictionary": Event()}
        def isolated(request, cancel, progress, operation=None):
            key = "conversion" if isinstance(request, ConversionRequest) else "dictionary"
            entered[key].set()
            if not releases[key].wait(8):
                raise TimeoutError("test cleanup not released")
            if cancel.is_set():
                raise WordlistCancelled()
            return (operation or run_wordlist_operation)(request, cancel, progress)
        runtime = SimpleNamespace(_exiting=False, _timer=Mock(), _features=[], _download_service=None,
            _capture_service=None, _crack_service=self.owner, main_window=None, tray_controller=Mock(),
            cache_maintenance=SimpleNamespace(active=False), _cache_exit_started=True)
        runtime._finish_exit = lambda: ResidentRuntime._finish_exit(runtime)
        with patch("modules.crack_services.wordlist_tools_service.run_isolated", side_effect=isolated), patch.object(self.app, "quit") as quit_app:
            try:
                page = self.page()
                self.service.start_async(probe=True)
                self.owner.wordlist_tools.start_async()
                self.wait(lambda: all(e.is_set() for e in entered.values()))
                self.assertFalse(self.owner.is_busy)
                self.assertTrue(self.owner.has_activity)
                page.dispose()
                rebuilt = self.page()
                self.assertTrue(rebuilt.stop_button.isEnabled())
                for button in rebuilt.input_card.findChildren(QPushButton):
                    self.assertFalse(button.isEnabled())
                for button in (rebuilt.probe_button, rebuilt.start_button, rebuilt.open_button, rebuilt.output_button):
                    self.assertFalse(button.isEnabled())
                self.assertTrue(all(not box.isEnabled() for box in rebuilt.formats.values()))
                rebuilt.stop_button.click()
                self.assertTrue(self.service._worker.cancel.is_set())
                self.assertFalse(rebuilt.stop_button.isEnabled())
                self.assertFalse(self.owner.wordlist_tools._worker.cancel.is_set())
                self.owner._last_options = {"after_action": "shutdown"}
                with patch.object(self.owner, "_start_background") as power:
                    self.owner._run_after_action()
                    power.assert_not_called()
                started = time.monotonic()
                ResidentRuntime.exit_application(runtime)
                self.assertLess(time.monotonic() - started, 0.2)
                self.assertTrue(self.owner.wordlist_tools._worker.cancel.is_set())
                quit_app.assert_not_called()
                releases["dictionary"].set()
                self.wait(lambda: not self.owner.wordlist_tools.is_busy)
                self.assertTrue(self.service.is_busy)
                quit_app.assert_not_called()
                releases["conversion"].set()
                self.wait(lambda: not self.owner.has_activity)
                self.wait(lambda: quit_app.called)
                self.assertFalse(self.service.start_async(probe=True))
            finally:
                for release in releases.values():
                    release.set()
                self.wait(lambda: not self.owner.has_activity)

    def test_immediate_cancel_and_bounded_log_replay(self):
        def stop(snapshot):
            if snapshot["state"] == "running":
                self.service.stop_async()
        self.service.snapshotChanged.connect(stop)
        self.service.start_async(probe=True)
        self.wait(lambda: not self.service.is_busy)
        self.service.snapshotChanged.disconnect(stop)
        self.assertEqual(self.service.snapshot["state"], "cancelled")
        with patch("modules.crack_services.wordlist_tools_service.logging.getLogger"):
            for index in range(510):
                self.service.log(f"conversion-replay-{index:04d}")
        self.assertEqual(len(self.service.messages), 500)
        page = self.page()
        text = page.info_panel.info_box.toPlainText()
        self.assertNotIn("conversion-replay-0009", text)
        self.assertIn("conversion-replay-0010", text)
        self.assertEqual(text.count("conversion-replay-0509"), 1)

    def test_three_task_slots_overlap_and_bidirectional_independent_stop(self):
        from .test_wordlist_tools_ui import WordlistToolsUiTests
        from modules.crack_services.wordlist_operations import run_wordlist_operation
        self.a = self.root / "dictionary.txt"
        self.a.write_bytes(b"password1\npassword2\n")
        self.wait_for = self.wait
        self.owner.wordlist_tools.set_preferences(dict(inputs=[str(self.a)], output_dir=str(self.root / "words-out")))
        releases = {"conversion": Event(), "dictionary": Event()}
        entered = {"conversion": Event(), "dictionary": Event()}
        def isolated(request, cancel, progress, operation=None):
            key = "conversion" if isinstance(request, ConversionRequest) else "dictionary"
            entered[key].set()
            if not releases[key].wait(8):
                raise TimeoutError("test task release timed out")
            if cancel.is_set():
                raise WordlistCancelled()
            return (operation or run_wordlist_operation)(request, cancel, progress)
        with WordlistToolsUiTests.fake_cracking(self) as (options, processes), patch(
                "modules.crack_services.wordlist_tools_service.run_isolated", side_effect=isolated):
            try:
                self.assertTrue(self.service.start_async(probe=True))
                self.assertTrue(self.owner.wordlist_tools.start_async())
                self.wait(lambda: all(e.is_set() for e in entered.values()))
                self.assertTrue(self.owner.start_async(options))
                self.wait(lambda: bool(processes))
                worker = self.owner._worker
                page = self.page()
                page.stop_button.click()
                self.assertFalse(worker._cancel.is_set())
                self.assertFalse(self.owner.wordlist_tools._worker.cancel.is_set())
                releases["conversion"].set()
                self.wait(lambda: not self.service.is_busy)
                self.assertTrue(self.owner.is_busy)
                self.assertTrue(self.owner.wordlist_tools.is_busy)
                releases["conversion"].clear()
                entered["conversion"].clear()
                self.assertTrue(self.service.start_async(probe=True))
                self.wait(entered["conversion"].is_set)
                self.owner.stop_async()
                self.wait(lambda: not self.owner.is_busy)
                self.assertFalse(self.service._worker.cancel.is_set())
                self.assertTrue(self.owner.has_activity)
                self.owner.wordlist_tools.stop_async()
                self.assertFalse(self.service._worker.cancel.is_set())
            finally:
                for release in releases.values():
                    release.set()
                self.wait(lambda: not self.service.is_busy and not self.owner.wordlist_tools.is_busy)
        self.assertEqual(self.service.snapshot["state"], "completed")

    def test_preferences_survive_new_service_and_failed_save(self):
        paths = [str(BASE_DIR / f"input-{i}.pcap") for i in range(45)]
        self.service.set_preferences(dict(inputs=paths, output_dir=str(BASE_DIR / "converted"),
                                          formats=["22000", "hccapx", "cap", "pcap"], splitter_sizes=[700, 300]))
        saved = self.service.preferences
        with patch.object(self.manager, "save", side_effect=OSError("synthetic write failure")):
            with self.assertRaises(OSError):
                self.service.set_preferences(dict(saved, formats=["pcap"]))
        self.assertEqual(self.service.preferences, saved)
        fresh = CrackService()
        try:
            fresh.configure_state(CaptureSettingsManager(self.manager.path))
            self.assertEqual(fresh.handshake_conversion.preferences, saved)
            self.assertEqual(len(fresh.handshake_conversion.preferences["inputs"]), 45)
            self.assertTrue(saved["output_dir"].startswith("{APP_DIR}"))
        finally:
            fresh.shutdown()
            fresh.deleteLater()

    def test_source_warnings_once_per_run_and_output_first_summary(self):
        from modules.crack_services.handshake_conversion import FORMATS
        self.source.write_bytes(self.source.read_bytes() + b"tail")
        self.service.set_preferences(dict(self.service.preferences, formats=list(FORMATS)))
        start = self.service._message_id
        self.assertTrue(self.service.start_async())
        self.wait(lambda: not self.service.is_busy)
        messages = [text for number, text, _ in self.service.messages if number > start]
        self.assertEqual(sum("文件尾部截断" in text for text in messages), 1)
        self.assertEqual(sum("当前暂不支持此转换" in text for text in messages), 1)
        self.assertFalse(any("准备转换" in text for text in messages))
        result = self.service.snapshot["result"]
        self.assertEqual((result["output_sources"], result["warning_sources"], result["no_output_sources"]), (1, 1, 0))
        self.assertIn("已输出 1 个来源，共 4 文件", self.service.snapshot["detail"])
        start = self.service._message_id
        self.assertTrue(self.service.start_async(probe=True))
        self.wait(lambda: not self.service.is_busy)
        messages = [text for number, text, _ in self.service.messages if number > start]
        self.assertEqual(sum("文件尾部截断" in text for text in messages), 1)
        self.assertEqual(sum("当前暂不支持此转换" in text for text in messages), 1)
        self.assertIn("可处理 1 个来源", self.service.snapshot["detail"])

    def test_forced_worker_failure_retains_latest_committed_source_snapshot(self):
        from modules.crack_services.wordlist_tools_service import _WordlistWorker
        request = ConversionRequest((str(self.source),), str(self.root / "out"), ("cap", "22000"))
        events = []
        result = run_conversion(request, Event(), events.append)
        worker = _WordlistWorker(request, self.service, run_conversion)
        self.service._worker = worker
        self.service._running_title = "转换中"
        self.service._snapshot["state"] = "stopping"
        worker.cancel.set()
        for payload in events:
            if payload.get("phase") == "文件已保存":
                worker._deliver_progress(payload)
        self.service._on_progress(worker, None)
        self.assertEqual(self.service.snapshot["result"]["files"], result["files"])
        self.assertEqual(self.service.snapshot["result"]["output_sources"], 1)
        worker.error = "injected forced worker failure"
        self.service._on_finished()
        snapshot = self.service.snapshot
        self.assertEqual(snapshot["state"], "failed")
        self.assertEqual(snapshot["result"]["state"], "failed")
        self.assertEqual(snapshot["result"]["files"], result["files"])
        self.assertEqual(len(snapshot["result"]["sources"]), 1)
        self.assertEqual(snapshot["result"]["unprocessed"], 0)
        self.assertEqual(snapshot["result"]["output_sources"], 1)
        self.assertEqual(snapshot["result"]["sources"][0]["status"], "failed")
        self.assertTrue(all(Path(p).is_file() for p in snapshot["result"]["files"]))


if __name__ == "__main__":
    unittest.main()
