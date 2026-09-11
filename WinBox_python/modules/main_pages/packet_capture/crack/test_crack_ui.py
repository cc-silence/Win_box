"""跑包页面离屏验证；配置只写临时目录，不启动外部程序。"""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QStyle, QStyleOptionButton, QWidget

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.crack_service import CrackService
from modules.crack_services.models import CrackDevice, CrackProgress, CrackTarget
from modules.capture_services.privacy_mask import MASKED_TEXT
from modules.dialog_theme import checkbox_theme_stylesheet
from ..capture_page_styles import CapturePageStyleManager
from ..openwrt.privacy_header_view import EYE_COLOR_DARK, EYE_COLOR_LIGHT, eye_rect
from .crack_page import CrackPage


class CrackUiTests(unittest.TestCase):
    """核验真实控件位置、互斥、表头点击及配置落盘后重建。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.manager = CaptureSettingsManager(Path(self.tmp.name) / "settings.json")
        self.service = CrackService()
        self.service.probe_devices_async = Mock()
        self.service.snapshot = replace(self.service.snapshot, devices=(
            CrackDevice("2", "Synthetic GPU", "gpu", "fake"),), targets=(
            CrackTarget(hash_file="fake", ssid="Synthetic SSID", bssid="00:11:22:33:44:55"),),
            task_state="running", progress=CrackProgress("fixture", 1, 10))
        self.service.snapshot = replace(self.service.snapshot, targets=tuple(
            replace(target, progress=self.service.snapshot.progress) for target in self.service.snapshot.targets))
        self.pages = []
        self.external = patch("subprocess.Popen", side_effect=AssertionError("GUI must not launch processes")).start()
        self.addCleanup(patch.stopall)

    def tearDown(self):
        self.app.setStyleSheet("")
        for page in self.pages:
            page.dispose()
            page.close()
            page.deleteLater()
        self.service.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def page(self, settings):
        page = CrackPage(self.service, settings)
        self.pages.append(page)
        page.resize(1100, 760)
        page.show()
        self.app.processEvents()
        return page

    def test_layout_privacy_and_saved_rebuild(self):
        settings = self.manager.normalize({"crack": {"hashcat_path": "", "gpu_device": "2"}})["crack"]
        page = self.page(settings)
        work = page.work_page
        self.assertLess(work.targets.geometry().bottom(), work.status_grid.y())
        self.assertLess(work.status_grid.geometry().bottom(), work.progress.y())
        table = work.targets
        table.selectRow(0)
        header = table.horizontalHeader()
        changed = []
        page.settingsChanged.connect(lambda: changed.append(True))
        for column in (2, 3):
            center = eye_rect(header._section_rect(column)).center()
            QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, center)
            self.assertEqual(table.item(0, column).text(), MASKED_TEXT)
            self.assertEqual(table.item(0, column).toolTip(), MASKED_TEXT)
        self.assertEqual(table.selected_indexes(), (0,))
        self.assertEqual(len(changed), 2)
        saved = self.manager.save({"crack": page.collect_settings()})
        self.assertTrue(saved["crack"]["mask_ssid_column"])
        rebuilt = self.page(self.manager.load()["crack"])
        for column in (2, 3):
            self.assertEqual(rebuilt.work_page.targets.item(0, column).text(), MASKED_TEXT)
            self.assertTrue(rebuilt.work_page.targets.horizontalHeader().is_masked(column))
        table.set_masked(False, False)
        self.assertEqual(table.item(0, 2).text(), "Synthetic SSID")
        self.assertEqual(table.item(0, 3).text(), "00:11:22:33:44:55")
        for light, color in ((True, EYE_COLOR_LIGHT), (False, EYE_COLOR_DARK)):
            table.set_light_theme(light)
            self.assertEqual(header._eye_color.name(), color)
            self.assertFalse(table.grab().isNull())

    def test_compute_rows_exclusive_and_settings_replay(self):
        page = self.page({"hashcat_path": "", "compute_mode": "gpu", "gpu_device": "2"})
        page.tabs.setCurrentIndex(1)
        self.app.processEvents()
        settings = page.settings_page
        for radio, combo in ((settings.cpu_radio, settings.cpu_core_combo), (settings.gpu_radio, settings.gpu_combo)):
            self.assertLess(abs(radio.geometry().center().y() - combo.geometry().center().y()), 3)
            self.assertLess(radio.geometry().right(), combo.geometry().left())
            self.assertLessEqual(combo.width(), 280)
        self.assertTrue(settings.gpu_radio.isChecked())
        settings.gpu_radio.click()
        self.assertTrue(settings.gpu_radio.isChecked())
        self.assertEqual(settings.gpu_combo.currentData(), "2")
        settings.cpu_radio.click()
        self.assertFalse(settings.gpu_radio.isChecked())
        self.assertTrue(settings.cpu_core_combo.isEnabled())
        self.assertFalse(settings.gpu_combo.isEnabled())
        settings.cpu_core_combo.setCurrentIndex(settings.cpu_core_combo.findData(1))
        saved = self.manager.save({"crack": page.collect_settings()})["crack"]
        rebuilt = self.page(self.manager.load()["crack"])
        self.assertTrue(rebuilt.settings_page.cpu_radio.isChecked())
        self.assertEqual(rebuilt.settings_page.cpu_core_combo.currentData(), 1)
        changes = []
        settings.settingsChanged.connect(lambda: changes.append(True))
        settings.load_settings(dict(saved, compute_mode="gpu", gpu_device="2"))
        self.assertFalse(changes)
        self.assertTrue(settings.gpu_radio.isChecked())
        self.assertTrue(settings.gpu_combo.isEnabled())
        self.assertFalse(settings.cpu_core_combo.isEnabled())
        self.service.snapshot = replace(self.service.snapshot, devices=())
        settings.load_settings(dict(saved, compute_mode="gpu", gpu_device="7"))
        self.assertEqual(settings.collect_settings()["gpu_device"], "7")
        self.assertTrue(settings.gpu_radio.isChecked())
        self.external.assert_not_called()

    def test_paused_controls_and_after_action_replay(self):
        patch("modules.crack_services.hashcat_runner.HashcatRunner.SUPPORTS_PAUSE", True).start()
        page = self.page({"hashcat_path": "", "after_action": "sleep"})
        tools = page.work_page.tools
        self.assertEqual(page.collect_settings()["after_action"], "sleep")
        self.service.snapshot = replace(self.service.snapshot, task_state="paused")
        self.service.snapshotChanged.emit(self.service.snapshot)
        self.assertTrue(tools.pause_button.isEnabled())
        self.assertTrue(tools.stop_button.isEnabled())
        self.assertFalse(tools.start_button.isEnabled())
        self.assertFalse(tools.import_button.isEnabled())
        actions = []
        page.actionRequested.connect(actions.append)
        tools.pause_button.click()
        tools.stop_button.click()
        self.assertEqual(actions, ["resume", "stop"])
        self.manager.save({"crack": page.collect_settings()})
        rebuilt = self.page(self.manager.load()["crack"])
        self.assertEqual(rebuilt.collect_settings()["after_action"], "sleep")

    def test_compact_layout_with_both_theme_styles(self):
        page = self.page({"hashcat_path": ""})
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            self.app.setStyleSheet(checkbox_theme_stylesheet(light))
            page.setStyleSheet(styles._capture_stylesheet(light))
            for width in (760, 1100):
                page.resize(width, 760)
                page.tabs.setCurrentIndex(0)
                self.app.processEvents()
                work = page.work_page
                self.assertLess(work.targets.geometry().bottom(), work.status_grid.y())
                self.assertLess(work.status_grid.geometry().bottom(), work.progress.y())
                page.tabs.setCurrentIndex(1)
                self.app.processEvents()
                settings = page.settings_page
                self.assertLess(abs(settings.cpu_radio.geometry().center().y()
                                    - settings.gpu_radio.geometry().center().y()), 3)
                self.assertLess(settings.cpu_core_combo.geometry().right(), settings.gpu_radio.x())
                self.assertLessEqual(settings.gpu_combo.geometry().right(), settings.gpu_combo.parentWidget().width())
                for radio, combo in ((settings.cpu_radio, settings.cpu_core_combo),
                                     (settings.gpu_radio, settings.gpu_combo)):
                    self.assertLess(abs(radio.geometry().center().y() - combo.geometry().center().y()), 3)
                    self.assertLess(radio.geometry().right(), combo.geometry().left())
                    self.assertLessEqual(combo.width(), 280)
                    self.assertIsInstance(radio, QCheckBox)
                settings.auto_open_dir.setChecked(True)
                for radio in (settings.cpu_radio, settings.gpu_radio):
                    radio.click()
                    self.app.processEvents()
                    images = []
                    for check in (radio, settings.auto_open_dir):
                        option = QStyleOptionButton()
                        check.initStyleOption(option)
                        rect = check.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, check)
                        images.append(check.grab(rect).toImage())
                    self.assertEqual(images[0], images[1])
                self.assertFalse(page.grab().isNull())

    def test_checkbox_save_rebuild_and_stable_identity(self):
        path = Path(self.tmp.name) / "input.22000"
        path.write_text("synthetic", encoding="ascii")
        self.service.snapshot = replace(self.service.snapshot, task_state="idle", targets=(
            CrackTarget(hash_file=str(path), ssid="fixture"),))
        page = self.page({"hashcat_path": ""})
        table = page.work_page.targets
        self.assertEqual(table.columnCount(), 5)
        self.assertEqual(table.horizontalHeaderItem(1).text(), "状态")
        self.assertEqual(table.horizontalHeaderItem(2).text(), "信号")
        item = table.item(0, 1)
        # 状态列原生复选框真实点击，行高亮不替代勾选。
        rect = table.visualItemRect(item)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(rect.left() + 8, rect.center().y()))
        self.assertTrue(self.service.snapshot.targets[0].selected)
        changed = []
        table.checkedChanged.connect(lambda *args: changed.append(args))
        header = table.horizontalHeader()
        QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier,
                         eye_rect(header._section_rect(2)).center())
        ssid_item = table.item(0, 2)
        self.assertEqual(ssid_item.text(), MASKED_TEXT)
        self.assertEqual(item.checkState(), Qt.Checked)
        self.assertFalse(changed)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(rect.left() + 8, rect.center().y()))
        self.assertFalse(self.service.snapshot.targets[0].selected)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(rect.left() + 8, rect.center().y()))
        self.assertTrue(self.service.snapshot.targets[0].selected)
        self.manager.save({"crack": page.collect_settings()})
        restored = CrackService()
        restored.set_saved_targets(self.manager.load()["crack"]["targets"])
        self.assertTrue(restored.snapshot.targets[0].selected)
        table.set_targets(restored.snapshot.targets)
        self.assertEqual(table.item(0, 1).checkState(), Qt.Checked)
        rebuilt = self.page(self.manager.load()["crack"])
        self.assertEqual(rebuilt.work_page.targets.item(0, 2).text(), MASKED_TEXT)
        self.assertEqual(rebuilt.work_page.targets.item(0, 1).checkState(), Qt.Checked)
        table.set_targets(restored.snapshot.targets, busy=True)
        self.assertFalse(table.item(0, 1).flags() & Qt.ItemIsEnabled)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(rect.left() + 8, rect.center().y()))
        self.assertTrue(self.service.snapshot.targets[0].selected)

    def test_portable_dictionary_display_save_and_explorer_arguments(self):
        from modules.config_manager import BASE_DIR
        from modules.platform_services.windows_shortcuts import select_file_in_explorer
        dictionary = BASE_DIR / "bin" / "crack_password.txt"
        page = self.page({"hashcat_path": "", "dictionaries": [
            {"path": "{APP_DIR}\\bin\\crack_password.txt", "enabled": True}]})
        settings = page.settings_page
        self.assertEqual(Path(settings.dict_list.item(0).data(Qt.UserRole)), dictionary)
        saved = self.manager.save({"crack": settings.collect_settings()})
        self.assertTrue(saved["crack"]["dictionaries"][0]["path"].startswith("{APP_DIR}"))
        settings.load_settings(self.manager.load()["crack"])
        self.assertEqual(Path(settings.dict_list.item(0).toolTip()), dictionary)
        with patch("PySide6.QtCore.QProcess") as process:
            process.return_value.startDetached.return_value = (True, 123)
            settings._locate_dictionary(settings.dict_list.item(0))
            process.return_value.setNativeArguments.assert_called_once_with(f'/select,"{dictionary.resolve()}"')
            process.return_value.setProgram.assert_called_once_with("explorer.exe")
        with self.assertRaises(FileNotFoundError):
            select_file_in_explorer(Path(self.tmp.name) / "missing file.txt")

    def test_row_menu_and_password_click_keep_column_identity(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page({"hashcat_path": ""})
        table = page.work_page.targets
        table.selectRow(0)
        self.assertFalse(self.service.snapshot.targets[0].selected)
        requested = []
        page.retryTargets.connect(requested.append)
        delete, retry, export, clear = object(), object(), object(), object()
        with patch("modules.dialog_theme.create_themed_menu") as menu:
            menu.return_value.addAction.side_effect = (delete, retry, export, clear)
            menu.return_value.exec.return_value = retry
            table._open_menu(QPoint(10, 10))
        self.assertEqual(requested, [(0,)])
        self.assertFalse(self.service.snapshot.targets[0].selected)
        exported = []
        page.exportTargets.connect(exported.append)
        with patch("modules.dialog_theme.create_themed_menu") as menu:
            menu.return_value.addAction.side_effect = (delete, retry, export, clear)
            menu.return_value.exec.return_value = export
            table._open_menu(QPoint(10, 10))
        self.assertEqual(exported, [(0,)])
        table.set_targets(self.service.snapshot.targets, {"fake": "fixture-password"})
        item = table.item(0, 4)
        self.assertEqual(table.horizontalHeaderItem(4).text(), "最终密码")
        table.scrollToItem(item)
        self.app.processEvents()
        with patch("modules.main_pages.packet_capture.crack.crack_target_table.QApplication") as application, patch(
                "modules.main_pages.packet_capture.crack.crack_target_table.FloatingFeedback"):
            QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, table.visualItemRect(item).center())
            application.clipboard.return_value.setText.assert_called_once_with("fixture-password")

    def test_status_checkbox_uses_shared_indicator_style(self):
        """状态列勾选框走公共 indicator 选择器，与路由器表同一样式。"""

        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page({"hashcat_path": ""})
        table = page.work_page.targets
        self.assertEqual(table.horizontalHeaderItem(1).text(), "状态")
        item = table.item(0, 1)
        self.assertTrue(bool(item.flags() & Qt.ItemIsUserCheckable))
        self.assertEqual(item.checkState(), Qt.Unchecked)
        self.assertEqual(table.item(0, 2).text(), "Synthetic SSID")

    def test_settings_info_panel_and_busy_feedback(self):
        """设置页右侧信息窗存在；探测/基准忙时按钮锁定改字，结束恢复。"""

        from modules.main_pages.info_panel import InfoPanel
        from modules.crack_services.models import CrackProgress

        info = InfoPanel()
        page = CrackPage(self.service, {"hashcat_path": ""}, settings_info_panel=info)
        self.pages.append(page)
        settings = page.settings_page
        self.assertIs(settings.info_panel, info)
        self.assertEqual(info.parentWidget(), settings.settings_splitter)
        # 忙时锁定并改字。
        busy_snapshot = replace(
            self.service.snapshot, task_state="starting",
            progress=CrackProgress(title="正在检测设备"))
        settings._apply_busy_state(busy_snapshot)
        self.assertFalse(settings.probe_button.isEnabled())
        self.assertFalse(settings.bench_button.isEnabled())
        self.assertEqual(settings.probe_button.text(), "检测中…")
        bench_snapshot = replace(
            self.service.snapshot, task_state="starting",
            progress=CrackProgress(title="正在测试性能"))
        settings._apply_busy_state(bench_snapshot)
        self.assertEqual(settings.bench_button.text(), "测试中…")
        # 空闲恢复。
        settings._apply_busy_state(replace(self.service.snapshot, task_state="idle"))
        self.assertTrue(settings.probe_button.isEnabled())
        self.assertTrue(settings.bench_button.isEnabled())
        self.assertEqual(settings.probe_button.text(), "检测设备")
        self.assertEqual(settings.bench_button.text(), "性能测试")
        # 设置通道独立于跑包通道（绕开 setUp 的 Mock，直接调真实方法）。
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        seen, seen_main = [], []
        self.service.settingsMessageGenerated.connect(lambda *args: seen.append(args))
        self.service.messageGenerated.connect(lambda *args: seen_main.append(args))
        self.assertFalse(CrackService.probe_devices_async(self.service, ""))
        self.assertTrue(any("hashcat" in text for text, _level in seen))
        self.assertFalse(seen_main)

    def test_native_cpu_settings_save_reopen_and_action_routing(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page(self.manager.normalize({"crack": {"compute_mode": "cpu", "cpu_threads": 1,
                                                           "hashcat_path": ""}})["crack"])
        form = page.settings_page
        self.assertTrue(form.cpu_radio.isChecked())
        self.assertTrue(form.cpu_core_combo.isEnabled())
        self.assertFalse(form.workload_combo.isEnabled())
        self.assertIn("内置 OpenSSL", form.cpu_radio.toolTip())
        saved = self.manager.save({"crack": page.collect_settings()})
        rebuilt = self.page(self.manager.load()["crack"])
        self.assertEqual(rebuilt.collect_settings()["compute_mode"], "cpu")
        self.assertEqual(rebuilt.collect_settings()["cpu_threads"], 1)
        self.assertEqual(saved["crack"]["hashcat_path"], "")
        actions = []
        rebuilt.actionRequested.connect(actions.append)
        rebuilt.settings_page.probe_button.click()
        rebuilt.settings_page.bench_button.click()
        self.assertEqual(actions, ["probe_devices", "benchmark"])
        rebuilt.settings_page.gpu_radio.click()
        self.assertTrue(rebuilt.settings_page.workload_combo.isEnabled())

    def test_export_default_dir_is_idempotent(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage

        base = Path(self.tmp.name) / "winbox跑包"
        first = PacketCapturePage._export_default_dir(str(base))
        self.assertEqual(Path(first).name, "导出包")
        # 已是导出包结尾不再追加，避免套娃。
        self.assertEqual(PacketCapturePage._export_default_dir(first), first)
        # 抓包旧尾巴先去掉再拼。
        grab = Path(self.tmp.name) / "winbox抓包"
        self.assertEqual(
            Path(PacketCapturePage._export_default_dir(str(grab))).parent, grab.parent)

    def test_info_splitter_sizes_roundtrip(self):
        from modules.main_pages.info_panel import InfoPanel

        settings = self.manager.normalize(
            {"crack": {"info_splitter_sizes": [600, 200]}})["crack"]
        self.assertEqual(settings["info_splitter_sizes"], [600, 200])
        info = InfoPanel()
        page = CrackPage(self.service, settings, info_panel=info)
        self.pages.append(page)
        page.resize(1100, 760)
        page.show()
        self.app.processEvents()
        sizes = page.work_page.left_splitter.sizes()
        self.assertEqual(len(sizes), 2)
        self.assertGreater(sizes[0], sizes[1])
        collected = page.collect_settings()["info_splitter_sizes"]
        self.assertEqual(len(collected), 2)
        self.assertTrue(all(40 <= value <= 2000 for value in collected))
        clamped = self.manager.normalize(
            {"crack": {"info_splitter_sizes": [5, 99999]}})["crack"]
        self.assertEqual(clamped["info_splitter_sizes"], [40, 2000])

    def test_settings_splitter_drag_save_rebuild_and_dictionary_directory(self):
        from modules.main_pages.info_panel import InfoPanel
        settings = self.manager.load()["crack"]
        page = CrackPage(self.service, settings, settings_info_panel=InfoPanel())
        self.pages.append(page)
        page.resize(1500, 800)
        page.tabs.setCurrentIndex(1)
        page.show()
        self.app.processEvents()
        form = page.settings_page
        splitter = form.settings_splitter
        self.assertEqual(form.layout().spacing(), 0)
        self.assertGreater(form.info_panel.maximumWidth(), 450)
        self.assertGreaterEqual(form.dict_list.height(), 240)
        self.assertEqual(form.info_panel.x() - form.scroll_area.geometry().right() - 1, splitter.handleWidth())
        changes = []
        form.settingsChanged.connect(lambda: changes.append(True))
        handle = splitter.handle(1)
        center = handle.rect().center()
        QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, center)
        QTest.mouseMove(handle, center - QPoint(180, 0), 10)
        QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, center - QPoint(180, 0))
        self.app.processEvents()
        self.assertTrue(changes)
        self.assertGreater(form.info_panel.width(), 450)
        before = splitter.sizes()
        fixture = Path(self.tmp.name) / "words.zip"
        fixture.write_bytes(b"dialog fixture only")
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileNames", return_value=([str(fixture)], "")):
            form._add_dictionaries()
        self.assertEqual(form._dictionary_start_dir(), self.tmp.name)
        self.manager.save({"crack": page.collect_settings()})
        saved = self.manager.load()["crack"]
        rebuilt = CrackPage(self.service, saved, settings_info_panel=InfoPanel())
        self.pages.append(rebuilt)
        rebuilt.resize(1500, 800)
        rebuilt.tabs.setCurrentIndex(1)
        rebuilt.show()
        self.app.processEvents()
        self.assertLess(abs(rebuilt.settings_page.settings_splitter.sizes()[1] - before[1]), 4)
        self.assertEqual(rebuilt.settings_page._dictionary_start_dir(), self.tmp.name)
        rebuilt.settings_page._dictionary_dir = str(Path(self.tmp.name) / "missing")
        self.assertEqual(Path(rebuilt.settings_page._dictionary_start_dir()), CaptureSettingsManager.resolve_path("{USER_DOWNLOADS}"))
        with patch("PySide6.QtWidgets.QFileDialog.getExistingDirectory", return_value=self.tmp.name):
            rebuilt.settings_page._add_dictionary_folder()
        self.assertEqual(rebuilt.settings_page.dict_list.count(), 2)
        original = rebuilt.settings_page.collect_settings()
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileNames", return_value=([], "")):
            rebuilt.settings_page._add_dictionaries()
        self.assertEqual(rebuilt.settings_page.collect_settings(), original)

    def test_active_target_privacy_history_and_stable_parameter_geometry(self):
        one = CrackTarget(hash_file="one", ssid="<b>private active SSID</b>", status="running")
        two = CrackTarget(hash_file="two", ssid="history", status="exhausted",
                          progress=CrackProgress(title="old", speed="1.0 H/s"))
        progress = CrackProgress(title="GPU dictionary", current=4_000_000_000, total=5_000_000_000,
            indeterminate=False, speed="123.4 kH/s", average_speed=120000, eta="01:02:00",
            hw="#1", temperature="65.0°C", utilization="99.0%", core_clock="1800.0MHz")
        self.service.snapshot = replace(self.service.snapshot, current_index=0, progress=progress,
                                       targets=(replace(one, progress=progress), two))
        page = self.page({"hashcat_path": ""})
        work = page.work_page
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            for width in (760, 1100):
                page.resize(width, 760)
                self.app.processEvents()
                labels = list(work._status_values.values()) + list(work._device_values.values())
                geometry = [label.geometry() for label in labels]
                device_geometry = work.device_grid.geometry()
                for speed, hardware in (("9.0 H/s", ""), ("999.9 GH/s", "#1 / #2 / #3")):
                    changed = replace(progress, speed=speed, hw=hardware, temperature="", fan="100.0%",
                                      utilization="0.0%", memory_clock="10000.0MHz")
                    self.service.snapshot = replace(self.service.snapshot, progress=changed,
                        targets=(replace(one, progress=changed), two))
                    self.service.snapshotChanged.emit(self.service.snapshot)
                    self.app.processEvents()
                    self.assertEqual([label.geometry() for label in labels], geometry)
                    self.assertEqual(work.device_grid.geometry(), device_geometry)
                    self.assertTrue(work.hw_label.isVisible())
                    self.assertEqual(work.percent_label.text(), "80.00%")
                work.targets.setCurrentCell(1, 2)
                self.assertEqual(work._status_values["target"].text(), one.ssid)
                self.assertEqual(work.progress.title_label.text(), progress.title)
                work.targets.set_masked(False, True, notify=True)
                self.assertEqual(work._status_values["target"].text(), MASKED_TEXT)
                self.assertEqual(work._status_values["target"].toolTip(), MASKED_TEXT)
                work.targets.set_masked(False, False)
                self.assertEqual(work._status_values["target"].textFormat(), Qt.PlainText)
        self.service.snapshot = replace(self.service.snapshot, task_state="paused")
        self.service.snapshotChanged.emit(self.service.snapshot)
        self.assertEqual(work._status_values["speed"].text(), "999.9 GH/s")
        self.service.snapshot = replace(self.service.snapshot, task_state="idle", targets=(replace(one, status="exhausted", progress=progress), two))
        self.service.snapshotChanged.emit(self.service.snapshot)
        work.targets.setCurrentCell(0, 2)
        work.targets.setCurrentCell(1, 2)
        self.assertEqual(work._status_values["speed"].text(), "1.0 H/s")

    def test_active_row_green_selected_hover_theme_and_terminal_clearing(self):
        from PySide6.QtCore import qInstallMessageHandler
        from PySide6.QtGui import QPalette
        errors = []
        previous = qInstallMessageHandler(lambda _kind, _context, text: errors.append(text))
        self.addCleanup(lambda: qInstallMessageHandler(previous))
        target = replace(self.service.snapshot.targets[0], status="running")
        self.service.snapshot = replace(self.service.snapshot, current_index=0, targets=(target,))
        page = self.page({"hashcat_path": ""})
        table = page.work_page.targets
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light, background, foreground in ((False, "#214732", "#d6f5df"), (True, "#ccebd5", "#154526")):
            page.setStyleSheet(styles._capture_stylesheet(light))
            table.set_light_theme(light)
            self.app.processEvents()
            self.assertEqual(table._active_palette.palette().color(QPalette.Window).name(), background)
            for selected in (False, True):
                table.selectRow(0) if selected else table.clearSelection()
                rect = table.visualItemRect(table.item(0, 2))
                for hover in (False, True):
                    QTest.mouseMove(table.viewport(), rect.center() if hover else QPoint(1, table.height() - 2))
                    self.app.processEvents()
                    image = table.viewport().grab().toImage()
                    for column in range(table.columnCount()):
                        cell = table.visualItemRect(table.item(0, column))
                        self.assertEqual(image.pixelColor(cell.right() - 8, cell.center().y()).name(), background)
                    text_colors = {image.pixelColor(x, y).name()
                                   for x in range(rect.left() + 5, rect.right() - 5)
                                   for y in range(rect.top() + 2, rect.bottom() - 2)}
                    self.assertIn(foreground, text_colors)
                    self.assertTrue(table.item(0, 2).data(Qt.UserRole + 1))
            table.set_targets((replace(target, status="exhausted"),), busy=False)
            self.assertFalse(table.item(0, 2).data(Qt.UserRole + 1))
            table.clearSelection()
            self.app.processEvents()
            self.assertNotEqual(table.viewport().grab().toImage().pixelColor(rect.right() - 8, rect.center().y()).name(), background)
            table.set_targets((target,), busy=True)
        self.assertFalse([text for text in errors if "parse" in text.lower() and "style" in text.lower()], errors)

    def test_target_selection_and_restart_replay_password_and_terminal_state(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle", targets=())
        self.service.configure_state(self.manager)
        self.service._last_options = {"output_dir": self.tmp.name, "auto_open_dir": False}
        one = CrackTarget(hash_file=str(Path(self.tmp.name) / "missing-input.22000"), source="synthetic-one", ssid="one")
        two = replace(one, hash_file=str(Path(self.tmp.name) / "two.22000"), ssid="two")
        self.service.snapshot = replace(self.service.snapshot, targets=(one, two), task_state="running")
        self.service._on_target_started(one.hash_file)
        self.service._on_progress({"title": "first dictionary", "speed": "3 kH/s", "current": 4000000000,
                                   "total": 5000000000, "job_index": 1, "job_total": 2, "job_text": "first"})
        self.service._on_target_done({"index": 0, "cracked": True, "password": " fixture-password "})
        self.service._on_target_started(two.hash_file)
        self.service._on_progress({"title": "second dictionary", "speed": "7 kH/s", "current": 7, "total": 10})
        self.service._on_target_done({"index": 1, "exhausted": True})
        self.service._on_queue_done({"cracked": 1, "failed": 0})
        self.service.deleteLater()
        self.service = CrackService()
        self.service.configure_state(self.manager)
        page = self.page(self.manager.load()["crack"])
        work = page.work_page
        self.assertEqual(work.targets.item(0, 4).text(), " fixture-password ")
        work.targets.setCurrentCell(0, 2)
        self.app.processEvents()
        self.assertEqual(work._status_values["speed"].text(), "3.0 kH/s")
        self.assertEqual(work.progress.progress_bar.value(), 8000)
        first_elapsed = work._status_values["elapsed"].text()
        work._tick_elapsed()
        self.assertEqual(work._status_values["elapsed"].text(), first_elapsed)
        work.targets.setCurrentCell(1, 2)
        self.assertEqual(work._status_values["speed"].text(), "7.0 kH/s")
        self.assertEqual(work.progress.title_label.text(), "second dictionary")
        self.service.reset_targets((0,))
        self.assertEqual(work.targets.item(0, 4).text(), " fixture-password ")
        rebuilt = self.page(self.manager.load()["crack"])
        rebuilt.work_page.targets.setCurrentCell(0, 2)
        self.assertEqual(rebuilt.work_page._status_values["speed"].text(), "3.0 kH/s")
        self.assertEqual(rebuilt.work_page.targets.item(0, 4).text(), " fixture-password ")
        self.service.snapshot = replace(self.service.snapshot, task_state="starting", current_index=-1,
                                        progress=CrackProgress(title="preparing archive"))
        self.service.snapshotChanged.emit(self.service.snapshot)
        self.assertEqual(rebuilt.work_page._status_values["speed"].text(), "—")
        self.service._on_target_started(two.hash_file)
        self.assertEqual(rebuilt.work_page.progress.title_label.text(), "准备跑包")


if __name__ == "__main__":
    unittest.main()
