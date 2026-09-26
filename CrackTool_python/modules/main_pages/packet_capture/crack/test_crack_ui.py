"""跑包页面离屏验证；配置只写临时目录，不启动外部程序。"""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QStyle, QStyleOptionButton, QWidget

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

    def test_gpu_batch_preference_and_batch_progress(self):
        settings = self.manager.normalize({})["crack"]
        page = self.page(settings)
        form = page._load_page("settings")
        self.assertTrue(form.gpu_dictionary_batch.isChecked())
        self.assertTrue(form.collect_settings()["gpu_dictionary_batch"])
        self.assertEqual(form.workload_combo.currentIndex(), 2)
        form.cpu_radio.setChecked(True)
        form._refresh_compute_enabled()
        self.assertFalse(form.gpu_dictionary_batch.isEnabled())
        form.gpu_radio.setChecked(True)
        form._refresh_compute_enabled()
        self.assertTrue(form.gpu_dictionary_batch.isEnabled())
        target = self.service.snapshot.targets[0]
        snapshot = replace(self.service.snapshot, batch_target_ids=(target.target_id, "second"))
        page.work_page.apply_snapshot(snapshot)
        self.assertIn("2", page.work_page._status_values["target"].text())
        self.assertNotIn(target.ssid, page.work_page._status_values["target"].text())
        for index, remaining in ((1, "2"), (2, "1"), (3, "0")):
            progress = replace(snapshot.progress, job_index=index, job_total=3)
            page.work_page.apply_snapshot(replace(snapshot, progress=progress))
            self.assertEqual(page.work_page._status_values["total"].text(), "3")
            self.assertEqual(page.work_page._status_values["remain"].text(), remaining)

    def test_gpu_batch_row_presentation_and_transitions(self):
        from .crack_target_table import _ROW_TONE_ROLE
        from PySide6.QtWidgets import QStyleOptionViewItem
        from PySide6.QtGui import QPalette

        targets = tuple(CrackTarget(target_id=str(i), hash_file=f"synthetic-{i}",
                                    ssid=f"Synthetic {i}", status="running") for i in range(2))
        self.service.snapshot = replace(self.service.snapshot, targets=targets, current_index=0)
        page = self.page({"hashcat_path": ""})
        work, table = page.work_page, page.work_page.targets
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))

        def apply(ids, rows=targets, state="running"):
            self.service.snapshot = replace(self.service.snapshot, targets=rows,
                                           batch_target_ids=ids, task_state=state)
            work.apply_snapshot(self.service.snapshot)
            self.app.processEvents()

        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            table.set_light_theme(light)
            apply(())
            self.assertEqual(table._items["0"].text(1), "跑包中")
            self.assertEqual(table._items["0"].data(1, _ROW_TONE_ROLE), "running")
            for state in ("running", "paused", "running"):
                apply(("0", "1"), state=state)
                for identity in ("0", "1"):
                    item = table._items[identity]
                    self.assertEqual(item.text(1), "批量跑包中")
                    for column in range(table.columnCount()):
                        self.assertEqual(item.data(column, _ROW_TONE_ROLE), "")
                        self.assertFalse(item.data(column, Qt.UserRole + 1))
                    option = QStyleOptionViewItem()
                    option.initFrom(table)
                    table.itemDelegate().initStyleOption(option, table.indexFromItem(item, 1))
                    self.assertNotEqual(option.backgroundBrush, table._running_palette.palette().brush(QPalette.Window))
                self.assertIn("2", work._status_values["target"].text())
            apply(("0", "1"), tuple(replace(t, status="interrupted", processed=True) for t in targets), "paused")
            self.assertEqual(table._items["0"].text(1), "未跑完")
            self.assertEqual(table._items["0"].data(1, _ROW_TONE_ROLE), "")
            apply(("0", "1"))
            # Replays caused by sorting/privacy retain batch presentation.
            table.set_targets(table._targets, busy=True)
            self.assertEqual(table._items["0"].text(1), "批量跑包中")
            apply(("1",))
            self.assertEqual(table._items["0"].data(1, _ROW_TONE_ROLE), "running")
            self.assertEqual(table._items["1"].data(1, _ROW_TONE_ROLE), "")
            apply(("0", "1"), (replace(targets[0], status="cracked"), targets[1]))
            self.assertEqual(table._items["0"].text(1), "已跑出")
            self.assertEqual(table._items["0"].data(1, _ROW_TONE_ROLE), "cracked")
            self.assertEqual(table._items["1"].text(1), "批量跑包中")
            for status in ("exhausted", "interrupted"):
                apply((), tuple(replace(t, status=status) for t in targets), "idle")
                self.assertFalse(table._batch_target_ids)
                self.assertEqual(table._items["1"].data(1, _ROW_TONE_ROLE), "")
                self.assertNotEqual(table._items["1"].text(1), "批量跑包中")
        self.assertEqual(tuple(t.status for t in targets), ("running", "running"))

    def test_batch_waiting_labels_survive_page_replay(self):
        page = self.page({"hashcat_path": ""})
        target = self.service.snapshot.targets[0]
        for label in ("等待下一字典", "等待下一轮", "等待本轮结束"):
            self.service.snapshot = replace(self.service.snapshot, targets=(replace(
                target, status="waiting", progress=CrackProgress(title=label)),))
            page.work_page.apply_snapshot(self.service.snapshot)
            table = page.work_page.targets
            self.assertEqual(table._items[target.target_id].text(1), label)
            table.set_targets(table._targets, busy=True)
            self.assertEqual(table._items[target.target_id].text(1), label)

    def test_wordlist_defaults_prefer_small_and_keep_saved_choice(self):
        settings = self.manager.normalize({})["crack"]
        self.assertFalse(settings["wordlist_tools"]["dedup_prefer_large"])
        page = self.page(settings)
        form = page._load_page("tools")
        self.assertTrue(form.dedup_keep_small.isChecked())
        self.assertFalse(form.dedup_keep_large.isChecked())
        self.assertFalse(form.collect_preferences()["dedup_prefer_large"])
        settings["wordlist_tools"]["dedup_prefer_large"] = True
        self.manager.save({"crack": settings})
        restored = self.manager.load()["crack"]["wordlist_tools"]
        self.assertTrue(restored["dedup_prefer_large"])
        self.service.wordlist_tools.set_preferences(restored)
        form._load_preferences()
        self.assertTrue(form.dedup_keep_large.isChecked())
        self.assertFalse(form.dedup_keep_small.isChecked())

    def wait_dictionary_import(self, form):
        """等待真实后台枚举，旧交互回归明确选择全部导入。"""
        from PySide6.QtCore import QEventLoop, QTimer
        from .dictionary_import_dialog import DictionaryDuplicateDialog
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        form.importFinished.connect(loop.quit)
        def accept_all(dialog):
            dialog.buttons[1].click()
            return dialog.result()
        with patch.object(DictionaryDuplicateDialog, "exec", accept_all):
            if form._cancel is not None:
                timer.start(5000)
                loop.exec()
        timer.stop()
        form.importFinished.disconnect(loop.quit)
        self.assertIsNone(form._cancel, "Dictionary worker did not finish")

    def test_layout_privacy_and_saved_rebuild(self):
        settings = self.manager.normalize({"crack": {"hashcat_path": "", "gpu_device": "2"}})["crack"]
        page = self.page(settings)
        work = page.work_page
        self.assertLess(work.targets.geometry().bottom(), work.status_grid.y())
        self.assertIs(work.progress.parentWidget(), work.status_grid)
        table = work.targets
        table.topLevelItem(0).setSelected(True)
        header = table.header()
        changed = []
        page.settingsChanged.connect(lambda: changed.append(True))
        for column in (2, 3):
            center = eye_rect(header._section_rect(column)).center()
            QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, center)
            self.assertEqual(table.topLevelItem(0).text(column), MASKED_TEXT)
            self.assertEqual(table.topLevelItem(0).toolTip(column), MASKED_TEXT)
        self.assertEqual(table.selected_target_ids(), (self.service.snapshot.targets[0].target_id,))
        self.assertEqual(len(changed), 2)
        saved = self.manager.save({"crack": page.collect_settings()})
        self.assertTrue(saved["crack"]["mask_ssid_column"])
        rebuilt = self.page(self.manager.load()["crack"])
        for column in (2, 3):
            self.assertEqual(rebuilt.work_page.targets.topLevelItem(0).text(column), MASKED_TEXT)
            self.assertTrue(rebuilt.work_page.targets.header().is_masked(column))
        table.set_masked(False, False)
        self.assertEqual(table.topLevelItem(0).text(2), "Synthetic SSID")
        self.assertEqual(table.topLevelItem(0).text(3), "00:11:22:33:44:55")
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
        self.assertEqual(table.headerItem().text(1), "状态")
        self.assertEqual(table.headerItem().text(2), "信号")
        item = table.topLevelItem(0)
        # 状态列原生复选框真实点击，行高亮不替代勾选。
        rect = table.visualRect(table.indexFromItem(item, 1))
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(rect.left() + 8, rect.center().y()))
        self.assertTrue(self.service.snapshot.targets[0].selected)
        changed = []
        table.checkedChanged.connect(lambda *args: changed.append(args))
        header = table.header()
        QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier,
                         eye_rect(header._section_rect(2)).center())
        ssid_item = table.topLevelItem(0)
        self.assertEqual(ssid_item.text(2), MASKED_TEXT)
        self.assertEqual(item.checkState(1), Qt.Checked)
        self.assertFalse(changed)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(rect.left() + 8, rect.center().y()))
        self.assertFalse(self.service.snapshot.targets[0].selected)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(rect.left() + 8, rect.center().y()))
        self.assertTrue(self.service.snapshot.targets[0].selected)
        self.manager.save({"crack": page.collect_settings()})
        restored = CrackService()
        restored.set_saved_targets(self.service.saved_targets_snapshot())
        self.assertTrue(restored.snapshot.targets[0].selected)
        table.set_targets(restored.snapshot.targets)
        self.assertEqual(table.topLevelItem(0).checkState(1), Qt.Checked)
        rebuilt = self.page(self.manager.load()["crack"])
        self.assertEqual(rebuilt.work_page.targets.topLevelItem(0).text(2), MASKED_TEXT)
        self.assertEqual(rebuilt.work_page.targets.topLevelItem(0).checkState(1), Qt.Checked)
        table.set_targets(restored.snapshot.targets, busy=True)
        self.assertFalse(table.topLevelItem(0).flags() & Qt.ItemIsUserCheckable)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(rect.left() + 8, rect.center().y()))
        self.assertTrue(self.service.snapshot.targets[0].selected)

    def test_portable_dictionary_display_save_and_explorer_arguments(self):
        from modules.config_manager import BASE_DIR
        from modules.platform_services.windows_shortcuts import select_file_in_explorer
        dictionary = BASE_DIR / "bin" / "crack_password.txt"
        page = self.page({"hashcat_path": "", "dictionaries": [
            {"path": "{APP_DIR}\\bin\\crack_password.txt", "enabled": True}]})
        settings = page.dictionary_page
        self.assertEqual(Path(settings.dict_list.topLevelItem(0).data(0, Qt.UserRole)), dictionary)
        saved = self.manager.save({"crack": settings.collect_settings()})
        self.assertTrue(saved["crack"]["dictionaries"][0]["path"].startswith("{APP_DIR}"))
        settings.load_settings(self.manager.load()["crack"])
        self.assertEqual(Path(settings.dict_list.topLevelItem(0).toolTip(0)), dictionary)
        with patch("PySide6.QtCore.QProcess") as process:
            process.return_value.startDetached.return_value = (True, 123)
            settings._locate_dictionary(settings.dict_list.topLevelItem(0))
            process.return_value.setNativeArguments.assert_called_once_with(f'/select,"{dictionary.resolve()}"')
            process.return_value.setProgram.assert_called_once_with("explorer.exe")
        with self.assertRaises(FileNotFoundError):
            select_file_in_explorer(Path(self.tmp.name) / "missing file.txt")

    def test_row_menu_and_password_click_keep_column_identity(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page({"hashcat_path": ""})
        table = page.work_page.targets
        table.topLevelItem(0).setSelected(True)
        self.assertFalse(self.service.snapshot.targets[0].selected)
        requested = []
        page.retryTargets.connect(requested.append)
        actions = {}
        position = table.visualItemRect(table.topLevelItem(0)).center()
        with patch("modules.dialog_theme.create_themed_menu") as menu:
            menu.return_value.addAction.side_effect = lambda label: actions.setdefault(label, Mock())
            menu.return_value.exec.side_effect = lambda *_: actions["重新跑选中（1）"]
            table._open_menu(position)
        self.assertEqual(requested, [(self.service.snapshot.targets[0].target_id,)])
        self.assertFalse(self.service.snapshot.targets[0].selected)
        exported = []
        page.exportTargets.connect(exported.append)
        with patch("modules.dialog_theme.create_themed_menu") as menu:
            menu.return_value.addAction.side_effect = lambda label: actions.setdefault(label, Mock())
            menu.return_value.exec.side_effect = lambda *_: actions["导出包（1）…"]
            table._open_menu(position)
        self.assertEqual(exported, [(self.service.snapshot.targets[0].target_id,)])
        table.set_targets(tuple(replace(t, status="cracked") for t in self.service.snapshot.targets), {"fake": "fixture-password"})
        item = table.topLevelItem(0)
        self.assertEqual(table.headerItem().text(4), "最终密码")
        table.scrollToItem(item)
        self.app.processEvents()
        with patch("modules.main_pages.packet_capture.crack.crack_target_table.QApplication") as application, patch(
                "modules.main_pages.packet_capture.crack.crack_target_table.FloatingFeedback"):
            QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, table.visualRect(table.indexFromItem(item, 4)).center())
            application.clipboard.return_value.setText.assert_called_once_with("fixture-password")

    def test_status_checkbox_uses_shared_indicator_style(self):
        """状态列勾选框走公共 indicator 选择器，与路由器表同一样式。"""

        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page({"hashcat_path": ""})
        table = page.work_page.targets
        self.assertEqual(table.headerItem().text(1), "状态")
        item = table.topLevelItem(0)
        self.assertTrue(bool(item.flags() & Qt.ItemIsUserCheckable))
        self.assertEqual(item.checkState(1), Qt.Unchecked)
        self.assertEqual(item.text(2), "Synthetic SSID")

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
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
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
        self.assertGreaterEqual(page.dictionary_page.dict_list.minimumHeight(), 240)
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
        with patch.object(page.dictionary_page.resource_picker, "choose", return_value=[str(fixture)]):
            page.dictionary_page._add_dictionaries()
        self.wait_dictionary_import(page.dictionary_page)
        self.assertEqual(page.dictionary_page._dictionary_start_dir(), self.tmp.name)
        self.manager.save({"crack": page.collect_settings()})
        saved = self.manager.load()["crack"]
        rebuilt = CrackPage(self.service, saved, settings_info_panel=InfoPanel())
        self.pages.append(rebuilt)
        rebuilt.resize(1500, 800)
        rebuilt.tabs.setCurrentIndex(1)
        rebuilt.show()
        self.app.processEvents()
        self.assertLess(abs(rebuilt.settings_page.settings_splitter.sizes()[1] - before[1]), 4)
        form = rebuilt.dictionary_page
        self.assertEqual(form._dictionary_start_dir(), self.tmp.name)
        with patch.object(form.resource_picker, "choose", return_value=[self.tmp.name]):
            form._add_dictionary_folder()
        self.wait_dictionary_import(form)
        self.assertEqual(form.dict_list.topLevelItemCount(), 2)
        original = form.collect_settings()
        with patch.object(form.resource_picker, "choose", return_value=[]):
            form._add_dictionaries()
        self.assertEqual(form.collect_settings(), original)

    def test_dictionary_external_drop_save_rebuild_and_guards(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page({"hashcat_path": "", "last_tab": "dictionary"})
        form = page.dictionary_page
        widget = form.dict_list
        paths = [Path(self.tmp.name) / name for name in ("words.txt", "words.ZIP", "words.7z", "words.gz")]
        for path in paths:
            path.write_bytes(b"reference only; extraction stays in the backend")
        paths.append(Path(self.tmp.name))
        changes = []
        form.settingsChanged.connect(lambda: changes.append(True))

        def drop(urls):
            mime = QMimeData()
            mime.setUrls(urls)
            for event_type in (QDragEnterEvent, QDragMoveEvent):
                event = event_type(QPoint(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                QApplication.sendEvent(widget.viewport(), event)
            event = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(widget.viewport(), event)
            return event.isAccepted()

        urls = [QUrl.fromLocalFile(str(path)) for path in paths]
        self.assertTrue(drop(urls + urls[:1]))
        self.wait_dictionary_import(form)
        self.assertEqual(widget.topLevelItemCount(), 5)
        self.assertEqual(len(changes), 1)
        self.assertTrue(drop(urls))
        self.wait_dictionary_import(form)
        self.assertEqual(len(changes), 1)
        widget.topLevelItem(0).setCheckState(0, Qt.Unchecked)
        first = widget.topLevelItem(0)
        form._move_dictionary(first, 4)
        self.assertIs(widget.topLevelItem(4), first)
        self.assertEqual(first.checkState(0), Qt.Unchecked)
        self.assertEqual(len(changes), 3)
        self.manager.save({"crack": page.collect_settings()})
        rebuilt = self.page(self.manager.load()["crack"])
        self.assertEqual(rebuilt.dictionary_page.collect_settings()["dictionaries"], form.collect_settings()["dictionaries"])
        with patch("modules.common_widgets.common_dialogs.MessageDialog") as notice:
            self.assertFalse(drop(urls[:1] + [QUrl("https://example.com/words.txt")]))
            self.assertEqual(notice.call_count, 1)
        with patch("modules.main_pages.packet_capture.crack.dictionary_settings_page.MessageDialog") as notice:
            self.assertTrue(drop([QUrl.fromLocalFile(str(Path(self.tmp.name) / "missing.txt"))]))
            self.wait_dictionary_import(form)
            self.assertEqual(notice.call_count, 1)
        for state in ("starting", "running", "paused", "stopping"):
            self.service.snapshot = replace(self.service.snapshot, task_state=state)
            self.service.snapshotChanged.emit(self.service.snapshot)
            self.assertFalse(widget.isEnabled())
            self.assertFalse(form.dict_add_button.isEnabled())
            self.assertFalse(drop(urls))
            self.assertFalse(form._append_dictionaries([str(paths[0])]))
        self.assertEqual(widget.topLevelItemCount(), 5)
        self.assertEqual(len(changes), 3)

    def test_active_target_privacy_history_and_stable_parameter_geometry(self):
        one = CrackTarget(hash_file="one", ssid="<b>private active SSID</b>" * 10, status="running")
        two = CrackTarget(hash_file="two", ssid="history", status="exhausted",
                          progress=CrackProgress(title="old", speed="1.0 H/s"))
        progress = CrackProgress(title="CPU 字典：" + "long_dictionary_" * 20 + ".txt", current=4_000_000_000, total=5_000_000_000,
            indeterminate=False, speed="123.4 kH/s", average_speed=120000, eta="01:02:00",
            hw="#1", temperature="65.0°C", utilization="99.0%", core_clock="1800.0MHz")
        self.service.snapshot = replace(self.service.snapshot, current_index=0, progress=progress,
                                       targets=(replace(one, progress=progress), two))
        page = self.page({"hashcat_path": ""})
        work = page.work_page
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            for width in (760, 1000, 1100):
                page.resize(width, 760)
                self.app.processEvents()
                self.assertEqual(page.width(), width)
                self.assertEqual(work.status_grid.layout().rowCount(), 2)
                self.assertEqual(work.device_grid.layout().rowCount(), 1)
                self.assertEqual(len(work._status_values), 8)
                self.assertEqual(len(work._device_values), 6)
                self.assertFalse(any(label.text() == "最后密码" for label in work.findChildren(QLabel)))
                self.assertFalse(work.progress.title_label.isVisible())
                bar = work.progress.progress_bar
                self.assertEqual(bar.mapTo(work.status_grid.parentWidget(), QPoint()).x(), work.status_grid.x())
                self.assertLess(bar.geometry().right(), work.percent_label.x())
                self.assertLess(work.percent_label.geometry().right(), work.guess_label.x())
                self.assertLessEqual(abs(bar.geometry().center().y() - work.guess_label.geometry().center().y()), 1)
                self.assertTrue(work.progress.rect().contains(work.guess_label.geometry()),
                                (work.progress.rect(), work.guess_label.geometry()))
                self.assertGreater(bar.width(), 0)
                self.assertEqual(work._status_values["dictionary"].text(), progress.title.removeprefix("CPU 字典："))
                for row, keys in enumerate((("target", "total", "remain", "elapsed"),
                                            ("dictionary", "eta", "speed", "avg"))):
                    for column, key in enumerate(keys):
                        self.assertIs(work.status_grid.layout().itemAtPosition(row, column * 2 + 1).widget(),
                                      work._status_values[key])
                        field = work.status_grid.layout().itemAtPosition(row, column * 2).widget()
                        value = work._status_values[key]
                        self.assertEqual(field.geometry().center().y(), value.geometry().center().y())
                        self.assertEqual(field.x(), work.status_grid.layout().itemAtPosition(0, column * 2).widget().x())
                        self.assertTrue(field.alignment() & Qt.AlignLeft)
                        self.assertTrue(value.alignment() & Qt.AlignLeft)
                        self.assertEqual(value.x(), work.status_grid.layout().itemAtPosition(0, column * 2 + 1).widget().x())
                for box in (work.status_grid, work.device_grid):
                    widgets = [box.layout().itemAt(index).widget() for index in range(box.layout().count())
                               if box.layout().itemAt(index).widget().isVisible()]
                    for widget in widgets:
                        self.assertGreater(widget.width(), 0)
                        self.assertTrue(box.rect().contains(widget.geometry()))
                    for left in widgets:
                        for right in widgets:
                            if left is not right:
                                self.assertFalse(left.geometry().intersects(right.geometry()))
                labels = list(work._status_values.values()) + list(work._device_values.values())
                geometry = [label.geometry() for label in labels]
                device_geometry = work.device_grid.geometry()
                for speed, hardware in (("", ""), ("9.0 H/s", "Synthetic GPU with a very long device name"),
                                        ("999.9 GH/s", "#1 / #2 / #3")):
                    changed = replace(progress, speed=speed, hw=hardware, temperature="", fan="100.0%",
                                      utilization="0.0%", memory_clock="10000.0MHz")
                    self.service.snapshot = replace(self.service.snapshot, progress=changed,
                        targets=(replace(one, progress=changed), two))
                    self.service.snapshotChanged.emit(self.service.snapshot)
                    self.app.processEvents()
                    self.assertEqual([label.geometry() for label in labels], geometry)
                    self.assertEqual(work.device_grid.geometry(), device_geometry)
                    self.assertTrue(work.hw_label.isVisible())
                    self.assertEqual(work.hw_label.toolTip(), hardware or "—")
                    self.assertEqual(work.percent_label.text(), "80.00%")
                    self.assertFalse(work.grab().isNull())
                work.targets.setCurrentItem(work.targets.topLevelItem(1), 2)
                self.assertEqual(work._status_values["target"].text(), one.ssid)
                self.assertEqual(work.progress.title_label.text(), progress.title)
                work.targets.set_masked(False, True, notify=True)
                self.assertEqual(work._status_values["target"].text(), MASKED_TEXT)
                self.assertEqual(work._status_values["target"].toolTip(), MASKED_TEXT)
                work.targets.set_masked(False, False)
                self.assertEqual(work._status_values["target"].textFormat(), Qt.PlainText)
        self.service.snapshot = replace(self.service.snapshot, task_state="paused")
        self.service.snapshotChanged.emit(self.service.snapshot)
        self.assertEqual(work._status_values["speed"].text(), "每秒 999,900,000,000 个密码")
        self.service.snapshot = replace(self.service.snapshot, task_state="idle", targets=(replace(one, status="exhausted", progress=progress), two))
        self.service.snapshotChanged.emit(self.service.snapshot)
        work.targets.setCurrentItem(work.targets.topLevelItem(0), 2)
        work.targets.setCurrentItem(work.targets.topLevelItem(1), 2)
        self.assertEqual(work._status_values["speed"].text(), "每秒 1 个密码")

    def test_dictionary_title_context_and_progress_states(self):
        page = self.page({"hashcat_path": ""})
        work = page.work_page
        for title, expected in (("CPU 字典：crack_password.txt", "crack_password.txt"),
                                ("GPU 字典：gpu_words.txt", "gpu_words.txt"),
                                ("字典：gpu_words.txt", "gpu_words.txt"),
                                ("字典：gpu_words.txt · 字典缓存准备", "gpu_words.txt · 字典缓存准备"),
                                ("CPU 字典：words.txt（已暂停）", "words.txt（已暂停）"),
                                ("准备字典：archive.zip", "准备字典：archive.zip"),
                                ("掩码：?d?d", "掩码：?d?d"), ("正在停止", "正在停止")):
            progress = CrackProgress(title=title, indeterminate=True, guess="candidate" * 100, eta="约 06:50:16")
            self.service.snapshot = replace(self.service.snapshot, progress=progress)
            self.service.snapshotChanged.emit(self.service.snapshot)
            self.app.processEvents()
            self.assertEqual(work._status_values["dictionary"].text(), expected)
            self.assertEqual(work._status_values["dictionary"].toolTip(), expected)
            self.assertEqual(work._status_values["eta"].text(), "约 6 时 50 分 16 秒")
            self.assertEqual(work.progress.progress_bar.maximum(), 0)
            self.assertFalse(work.progress.title_label.isVisible())
            self.assertTrue(work.guess_label.text().endswith(progress.guess))
        self.service.snapshot = replace(self.service.snapshot, task_state="idle", targets=(), progress=CrackProgress())
        self.service.snapshotChanged.emit(self.service.snapshot)
        self.assertFalse(work.progress.isVisible())

    def test_shared_router_progress_keeps_title_and_idle_behavior(self):
        """跑包的局部布局调整不能改变路由器进度标题与空闲隐藏。"""
        from ..openwrt.task_progress import CaptureTaskProgress

        page = self.page({"hashcat_path": ""})
        progress = CaptureTaskProgress(page)
        progress.resize(500, 30)
        progress.apply_progress(CrackProgress(title="任务阶段", detail="阶段说明", current=2,
                                             total=10, indeterminate=False), "running")
        self.app.processEvents()
        self.assertTrue(progress.title_label.isVisible())
        self.assertEqual(progress.title_label.text(), "任务阶段")
        self.assertEqual(progress.layout().indexOf(progress.title_label), 0)
        self.assertLess(progress.title_label.geometry().right(), progress.progress_bar.x())
        self.assertEqual(progress.progress_bar.toolTip(), "阶段说明")
        self.assertEqual(progress.progress_bar.value(), 2)
        progress.apply_progress(CrackProgress(), "idle")
        self.assertFalse(progress.isVisible())
        self.assertEqual(progress.progress_bar.toolTip(), "")

    def test_dictionary_columns_batch_menu_delete_and_internal_drop(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page({"last_tab": "dictionary"})
        form = page.dictionary_page
        widget = form.dict_list
        paths = [Path(self.tmp.name) / name for name in ("a.txt", "b.zip", "c.txt")]
        for path in paths:
            path.write_bytes(b"reference")
        self.assertTrue(form._append_dictionaries([str(path) for path in paths]))
        self.wait_dictionary_import(form)
        self.assertEqual(widget.columnCount(), 3)
        self.assertEqual([widget.headerItem().text(i) for i in range(3)], ["字典名称", "大小", "所在位置"])
        for row, path in enumerate(paths):
            item = widget.topLevelItem(row)
            self.assertEqual(item.text(1), "9 字节")
            self.assertEqual(item.text(2), str(path.parent))
            self.assertFalse(item.icon(0).isNull())
            self.assertFalse(item.flags() & Qt.ItemIsDropEnabled)
        first, second = widget.topLevelItem(0), widget.topLevelItem(1)
        first.setSelected(True)
        second.setSelected(True)
        for chosen, expected in (("取消勾选选中项", Qt.Unchecked), ("勾选选中项", Qt.Checked),
                                 ("全部取消勾选", Qt.Unchecked), ("全部勾选", Qt.Checked)):
            actions = {}
            with patch("modules.dialog_theme.create_themed_menu") as menu:
                menu.return_value.addAction.side_effect = lambda label: actions.setdefault(label, object())
                menu.return_value.exec.side_effect = lambda *_: actions[chosen]
                form._open_dict_menu(widget.visualItemRect(first).center())
            self.assertEqual([item.checkState(0) for item in (first, second)], [expected, expected])
            self.assertEqual(widget.topLevelItem(2).checkState(0),
                             expected if chosen.startswith("全部") else Qt.Checked)

        class InternalDrop(QDropEvent):
            def source(self):
                return widget
        mime = QMimeData()
        event = InternalDrop(QPointF(10, widget.viewport().height() - 1), Qt.MoveAction,
                             mime, Qt.LeftButton, Qt.NoModifier)
        widget.dropEvent(event)
        self.assertTrue(event.isAccepted())
        self.assertEqual([widget.topLevelItem(i).text(0) for i in range(3)], ["c.txt", "a.txt", "b.zip"])
        self.manager.save({"crack": page.collect_settings()})
        rebuilt = self.page(self.manager.load()["crack"])
        self.assertEqual(rebuilt.collect_settings()["dictionaries"], page.collect_settings()["dictionaries"])
        QTest.keyClick(widget, Qt.Key_Delete)
        self.assertEqual(widget.topLevelItemCount(), 1)
        self.assertTrue(all(path.exists() for path in paths))

    def test_target_file_drop_uses_async_import_and_rejects_busy_remote(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page({"compute_mode": "gpu"})
        widget = page.work_page.targets
        source = Path(self.tmp.name) / "synthetic.22000"
        from modules.crack_services.test_native_cpu import fixture
        source.write_text(fixture(), encoding="ascii")
        from PySide6.QtCore import QEventLoop, QTimer
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        def finish_when_idle():
            if not self.service.is_busy:
                loop.quit()
        self.service.activityChanged.connect(finish_when_idle)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(source))])
        widget.dropEvent(QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertTrue(self.service.is_busy)
        timer.start(3000)
        loop.exec()
        timer.stop()
        self.service.activityChanged.disconnect(finish_when_idle)
        self.assertFalse(self.service.is_busy)
        self.assertEqual(len(self.service.snapshot.targets), 2)
        self.assertEqual(self.service.snapshot.targets[-1].ssid, "IEEE")
        for state, url in (("running", QUrl.fromLocalFile(str(source))), ("idle", QUrl("https://example.com/a.cap"))):
            widget.set_targets(self.service.snapshot.targets, busy=state == "running")
            mime.setUrls([url])
            event = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            widget.dropEvent(event)
            self.assertFalse(event.isAccepted())

    def test_dictionary_dialog_buttons_metadata_context_and_checkbox_paint(self):
        from .dictionary_import_dialog import DictionaryDuplicateDialog
        paths = [str(Path(self.tmp.name) / ("long_name_" * 12 + str(i) + ".txt")) for i in range(2)]
        suspects = [{"path": path, "size": 1234567890123, "matches": (str(Path(self.tmp.name) / "prior.txt"),)}
                    for path in paths]
        for button, expected in ((0, set()), (1, set(paths)), (2, {paths[0]})):
            dialog = DictionaryDuplicateDialog(suspects, lambda: True)
            dialog.show()
            self.app.processEvents()
            table = dialog.table
            self.assertEqual(table.topLevelItem(0).text(1), "1234567890123")
            self.assertEqual(table.topLevelItem(0).toolTip(2), paths[0])
            index = table.indexFromItem(table.topLevelItem(0), 0)
            point = dialog.checkbox_paint.indicator_rect(index).center()
            QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.assertEqual(table.topLevelItem(0).checkState(0), Qt.Checked)
            actions = {}
            with patch("modules.main_pages.packet_capture.crack.dictionary_import_dialog.create_themed_menu") as menu, patch(
                    "modules.platform_services.windows_shortcuts.select_file_in_explorer") as locate:
                menu.return_value.addAction.side_effect = lambda label: actions.setdefault(label, object())
                menu.return_value.exec.side_effect = lambda *_: actions["打开新文件所在位置"]
                dialog._open_menu(table.visualItemRect(table.topLevelItem(0)).center())
                self.assertEqual(locate.call_args.args[0], Path(paths[0]))
                menu.return_value.exec.side_effect = lambda *_: actions["打开匹配文件所在位置：" + suspects[0]["matches"][0]]
                dialog._open_menu(table.visualItemRect(table.topLevelItem(0)).center())
                self.assertEqual(locate.call_args.args[0], Path(suspects[0]["matches"][0]))
            dialog.buttons[button].click()
            self.assertEqual(dialog.result(), dialog.Accepted)
            self.assertEqual(dialog.accepted_paths, expected)
            dialog.deleteLater()

    def test_dictionary_tab_height_mask_reopen_and_busy(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        page = self.page({"last_tab": "dictionary"})
        self.assertEqual([page.tabs.tabText(i) for i in range(3)], ["跑包", "设置", "字典设置"])
        self.assertFalse(hasattr(page.settings_page, "dict_list"))
        self.assertFalse(hasattr(page.settings_page, "mask_edit"))
        form = page.dictionary_page
        self.assertEqual(form.collect_settings()["dictionary_table_height"], 240)
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            page.setStyleSheet(styles._capture_stylesheet(light))
            for width in (760, 1100):
                page.resize(width, 760)
                self.app.processEvents()
                self.assertFalse(form.grab().isNull())
        handle = form.dictionary_resize_handle
        # 显式全局坐标拖动，验证上下界；隐藏页不能覆盖保存高度。
        for delta, expected in ((400, 640), (10000, 2000), (-10000, 240), (200, 440)):
            handle.mousePressEvent(SimpleNamespace(button=lambda: Qt.LeftButton,
                globalPosition=lambda: QPointF(0, 100), accept=lambda: None))
            handle.mouseMoveEvent(SimpleNamespace(globalPosition=lambda: QPointF(0, 100 + delta), accept=lambda: None))
            handle.mouseReleaseEvent(SimpleNamespace(button=lambda: Qt.LeftButton, accept=lambda: None))
            self.assertEqual(form.collect_settings()["dictionary_table_height"], expected)
        form.mask_edit.setText("?d?d")
        page.settings_page.workload_combo.setCurrentIndex(0)
        page.settings_page.auto_open_dir.setChecked(False)
        for key in ("work", "settings", "dictionary", "tools", "conversion"):
            page.tabs.setCurrentIndex(("work", "settings", "dictionary", "tools", "conversion").index(key))
            self.manager.save({"crack": page.collect_settings()})
            rebuilt = self.page(self.manager.load()["crack"])
            self.assertEqual(rebuilt.collect_settings()["last_tab"], key)
            self.assertEqual(rebuilt.dictionary_page.collect_settings()["dictionary_table_height"], 440)
            self.assertEqual(rebuilt.collect_settings()["mask"], "?d?d")
            self.assertEqual(rebuilt.collect_settings()["workload"], 1)
            self.assertFalse(rebuilt.collect_settings()["auto_open_dir"])
        for state in ("starting", "running", "paused", "stopping"):
            self.service.snapshot = replace(self.service.snapshot, task_state=state)
            self.service.snapshotChanged.emit(self.service.snapshot)
            self.assertFalse(form.mask_edit.isEnabled())
            self.assertFalse(handle.isEnabled())

    def test_dictionary_checkbox_drag_batches_save_and_worker_cancel(self):
        from threading import Event, get_ident
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtGui import QMouseEvent
        from modules.crack_services.dictionary_sources import prepare_dictionary_import
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        paths = [Path(self.tmp.name) / f"{i}.txt" for i in range(3)]
        for i, path in enumerate(paths):
            path.write_bytes(b"x" * (i + 1))
        page = self.page({"last_tab": "dictionary", "dictionaries": [
            {"path": str(path), "enabled": False} for path in paths]})
        form = page.dictionary_page
        table = form.dict_list
        changes = []
        form.settingsChanged.connect(lambda: changes.append(True))
        first = form.checkbox_paint.indicator_rect(table.indexFromItem(table.topLevelItem(0), 0)).center()
        last = form.checkbox_paint.indicator_rect(table.indexFromItem(table.topLevelItem(2), 0)).center()
        QTest.mousePress(table.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        QApplication.sendEvent(table.viewport(), QMouseEvent(QEvent.MouseMove, QPointF(last),
            QPointF(table.viewport().mapToGlobal(last)), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(changes, [])
        QTest.mouseRelease(table.viewport(), Qt.LeftButton, Qt.NoModifier, last)
        self.assertEqual(len(changes), 1)
        self.assertEqual([table.topLevelItem(i).checkState(0) for i in range(3)], [Qt.Checked] * 3)
        original = form.collect_settings()
        gate, entered = Event(), Event()
        threads = []
        def prepare(existing, selected, cancel):
            threads.append(get_ident())
            entered.set()
            if not gate.wait(3):
                raise TimeoutError("test gate")
            return prepare_dictionary_import(existing, selected, cancel)
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        form.importFinished.connect(loop.quit)
        with patch("modules.crack_services.dictionary_sources.prepare_dictionary_import", prepare):
            self.assertTrue(form._append_dictionaries([str(paths[0])]))
            self.assertTrue(entered.wait(1))
            self.assertNotEqual(threads[0], get_ident())
            self.assertFalse(table.isEnabled())
            form.cancel_button.click()
            gate.set()
            timer.start(4000)
            loop.exec()
        timer.stop()
        form.importFinished.disconnect(loop.quit)
        self.assertIsNone(form._cancel)
        self.assertEqual(form.collect_settings(), original)
        self.assertEqual(len(changes), 1)
        self.assertTrue(table.isEnabled())

    def test_dictionary_more_than_32_rows_save_reopen(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        paths = [Path(self.tmp.name) / f"dictionary-{i}.txt" for i in range(40)]
        for index, path in enumerate(paths):
            path.write_bytes(b"x" * (index + 1))
        page = self.page({"last_tab": "dictionary"})
        form = page.dictionary_page
        changes = []
        form.settingsChanged.connect(lambda: changes.append(True))
        self.assertTrue(form._append_dictionaries(list(map(str, paths))))
        self.wait_dictionary_import(form)
        self.assertEqual(form.dict_list.topLevelItemCount(), 40)
        self.assertEqual(len(changes), 1)
        self.manager.save({"crack": page.collect_settings()})
        rebuilt = self.page(self.manager.load()["crack"])
        self.assertEqual(rebuilt.dictionary_page.dict_list.topLevelItemCount(), 40)

    def test_dictionary_import_cancel_review_busy_and_atomic_commit(self):
        from .dictionary_import_dialog import DictionaryDuplicateDialog, DictionaryDuplicateReportDialog
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")
        prior = Path(self.tmp.name) / "prior.txt"
        suspect = Path(self.tmp.name) / "suspect.txt"
        second_suspect = Path(self.tmp.name) / "second-suspect.txt"
        clean = Path(self.tmp.name) / "clean.txt"
        prior.write_bytes(b"same size")
        suspect.write_bytes(b"different")
        second_suspect.write_bytes(b"same-size")
        clean.write_bytes(b"clean distinct size")
        page = self.page({"last_tab": "dictionary", "dictionaries": [{"path": str(prior), "enabled": True}]})
        form = page.dictionary_page
        original = form.collect_settings()
        self.manager.save({"crack": page.collect_settings()})
        persisted = self.manager.load()
        changes = []
        form.settingsChanged.connect(lambda: changes.append(True))
        from PySide6.QtCore import QEventLoop, QTimer
        for mode in ("cancel", "busy", "skip", "all", "selected"):
            self.service.snapshot = replace(self.service.snapshot, task_state="idle")
            form.load_settings(original)
            changes.clear()
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            form.importFinished.connect(loop.quit)
            def review(dialog):
                self.assertFalse(form.dict_list.isEnabled())
                self.assertFalse(form.mask_edit.isEnabled())
                self.assertEqual(dialog.table.topLevelItemCount(), 2)
                self.assertEqual({dialog.table.topLevelItem(i).data(0, Qt.UserRole)["path"]
                                  for i in range(2)}, {str(suspect), str(second_suspect)})
                if mode == "busy":
                    self.service.snapshot = replace(self.service.snapshot, task_state="running")
                    self.service.snapshotChanged.emit(self.service.snapshot)
                elif mode == "cancel":
                    dialog.close()
                else:
                    if mode == "selected":
                        dialog.table.topLevelItem(0).setCheckState(0, Qt.Checked)
                    dialog.buttons[{"skip": 0, "all": 1, "selected": 2}[mode]].click()
                return dialog.result()
            with patch.object(DictionaryDuplicateDialog, "exec", review), \
                    patch.object(DictionaryDuplicateReportDialog, "exec", return_value=1):
                self.assertTrue(form._append_dictionaries([str(suspect), str(second_suspect), str(clean)]))
                self.assertEqual(form.collect_settings(), original)
                self.assertFalse(form._append_dictionaries([str(clean)]))
                timer.start(5000)
                loop.exec()
            timer.stop()
            form.importFinished.disconnect(loop.quit)
            self.assertIsNone(form._cancel)
            if mode in {"cancel", "busy"}:
                self.assertEqual(form.collect_settings(), original)
                self.assertEqual(changes, [])
                self.assertEqual(self.manager.load(), persisted)
            else:
                expected = {str(prior), str(clean)}
                if mode in {"all", "selected"}:
                    expected.add(str(suspect))
                if mode == "all":
                    expected.add(str(second_suspect))
                self.assertEqual({form.dict_list.topLevelItem(i).data(0, Qt.UserRole)
                                  for i in range(form.dict_list.topLevelItemCount())}, expected)
                self.assertEqual(len(changes), 1)

    def test_default_gpu_running_label_and_provenance_replay(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="idle", targets=())
        self.service.configure_state(self.manager)
        target = CrackTarget(hash_file="synthetic", status="cracked", found_dictionary="archive.zip / nested/words.txt")
        self.service.snapshot = replace(self.service.snapshot, targets=(target,))
        self.service._persist_targets()
        page = self.page(self.manager.load()["crack"])
        self.assertTrue(page.settings_page.gpu_radio.isChecked())
        self.assertEqual(page.work_page.targets.topLevelItem(0).text(5), target.found_dictionary)
        self.assertEqual(self.service._state_store.load()[0]["found_dictionary"], target.found_dictionary)
        page.work_page.tools.set_state("running", has_targets=True)
        self.assertEqual(page.work_page.tools.start_button.text(), "跑包中……")
        self.assertFalse(hasattr(page.work_page.tools, "clear_button"))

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
                table.topLevelItem(0).setSelected(selected)
                rect = table.visualRect(table.indexFromItem(table.topLevelItem(0), 2))
                for hover in (False, True):
                    QTest.mouseMove(table.viewport(), rect.center() if hover else QPoint(1, table.height() - 2))
                    self.app.processEvents()
                    image = table.viewport().grab().toImage()
                    for column in range(table.columnCount()):
                        cell = table.visualRect(table.indexFromItem(table.topLevelItem(0), column))
                        self.assertEqual(image.pixelColor(cell.right() - 8, cell.center().y()).name(), background)
                    text_colors = {image.pixelColor(x, y).name()
                                   for x in range(rect.left() + 5, rect.right() - 5)
                                   for y in range(rect.top() + 2, rect.bottom() - 2)}
                    self.assertIn(foreground, text_colors)
                    self.assertTrue(table.topLevelItem(0).data(2, Qt.UserRole + 1))
            table.set_targets((replace(target, status="exhausted"),), busy=False)
            self.assertFalse(table.topLevelItem(0).data(2, Qt.UserRole + 1))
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
        two = replace(one, target_id="two", hash_file=str(Path(self.tmp.name) / "two.22000"), ssid="two")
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
        self.assertEqual(work.targets.topLevelItem(0).text(4), " fixture-password ")
        work.targets.setCurrentItem(work.targets.topLevelItem(0), 2)
        self.app.processEvents()
        self.assertEqual(work._status_values["speed"].text(), "每秒 3,000 个密码")
        self.assertEqual(work.progress.progress_bar.value(), 8000)
        first_elapsed = work._status_values["elapsed"].text()
        work._tick_elapsed()
        self.assertEqual(work._status_values["elapsed"].text(), first_elapsed)
        work.targets.setCurrentItem(work.targets.topLevelItem(1), 2)
        self.assertEqual(work._status_values["speed"].text(), "每秒 7,000 个密码")
        self.assertEqual(work.progress.title_label.text(), "second dictionary")
        self.service.reset_targets((two.target_id,))
        self.assertEqual(work.targets.topLevelItem(0).text(4), " fixture-password ")
        rebuilt = self.page(self.manager.load()["crack"])
        rebuilt.work_page.targets.setCurrentItem(rebuilt.work_page.targets.topLevelItem(0), 2)
        self.assertEqual(rebuilt.work_page._status_values["speed"].text(), "每秒 3,000 个密码")
        self.assertEqual(rebuilt.work_page.targets.topLevelItem(0).text(4), " fixture-password ")
        self.service.snapshot = replace(self.service.snapshot, task_state="starting", current_index=-1,
                                        progress=CrackProgress(title="preparing archive"))
        self.service.snapshotChanged.emit(self.service.snapshot)
        self.assertEqual(rebuilt.work_page._status_values["speed"].text(), "—")
        self.service._on_target_started(two.hash_file)
        self.assertEqual(rebuilt.work_page.progress.title_label.text(), "准备跑包")


if __name__ == "__main__":
    unittest.main()
