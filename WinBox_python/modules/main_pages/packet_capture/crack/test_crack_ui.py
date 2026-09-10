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
        for column in (2, 4):
            center = eye_rect(header._section_rect(column)).center()
            QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, center)
            self.assertEqual(table.item(0, column).text(), MASKED_TEXT)
            self.assertEqual(table.item(0, column).toolTip(), MASKED_TEXT)
        self.assertEqual(table.selected_indexes(), (0,))
        self.assertEqual(len(changed), 2)
        saved = self.manager.save({"crack": page.collect_settings()})
        self.assertTrue(saved["crack"]["mask_ssid_column"])
        rebuilt = self.page(self.manager.load()["crack"])
        for column in (2, 4):
            self.assertEqual(rebuilt.work_page.targets.item(0, column).text(), MASKED_TEXT)
            self.assertTrue(rebuilt.work_page.targets.horizontalHeader().is_masked(column))
        table.set_masked(False, False)
        self.assertEqual(table.item(0, 2).text(), "Synthetic SSID")
        self.assertEqual(table.item(0, 4).text(), "00:11:22:33:44:55")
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
        self.assertEqual(table.columnCount(), 6)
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
        delete, retry, clear = object(), object(), object()
        with patch("modules.dialog_theme.create_themed_menu") as menu:
            menu.return_value.addAction.side_effect = (delete, retry, clear)
            menu.return_value.exec.return_value = retry
            table._open_menu(QPoint(10, 10))
        self.assertEqual(requested, [(0,)])
        self.assertFalse(self.service.snapshot.targets[0].selected)
        table.set_targets(self.service.snapshot.targets, {"fake": "fixture-password"})
        item = table.item(0, 5)
        self.assertEqual(table.horizontalHeaderItem(5).text(), "最终密码")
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
        self.assertEqual(info.parentWidget(), settings)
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


if __name__ == "__main__":
    unittest.main()
