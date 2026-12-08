"""下载行按需创建与释放的离屏回归，不联网、不执行脚本、不修改配置。"""

import copy
import os
from pathlib import Path
from configparser import ConfigParser
from contextlib import ExitStack
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QProgressBar, QToolButton, QWidget
from shiboken6 import isValid

from modules.config_manager import ConfigManager, DownloadConfigManager
from modules.config_services.software_items_manager import SoftwareItemsConfigManager
from modules.download_services.download_state_manager import DownloadStateManager
from modules.main_pages.download.download_status import (
    STATUS_ARCH_MISMATCH, STATUS_CHECK_FAILED, STATUS_DONE, STATUS_DOWNLOADING,
    STATUS_NOT_CHECKED, STATUS_NO_UPDATE, STATUS_PAUSED, STATUS_READY_DOWNLOAD,
)
from modules.main_pages.software_download_page import SoftwareDownloadPage
from modules.ui_scale_manager import UiScaleManager
from modules.update_services.update_settings_manager import UpdateSettingsManager


class DownloadRowLifetimeTests(unittest.TestCase):
    """用真实页面覆盖折叠、隐藏状态更新和重复进入的资源生命周期。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        """替换配置读写和磁盘扫描，保留真实控件及页面协调器。"""
        stack = ExitStack()
        self.addCleanup(stack.close)

        def config(defaults):
            result = ConfigParser()
            result.read_dict(defaults)
            return result

        self.data = {"items": [{"type": "folder", "id": "folder", "name": "Fixture", "children": [
            {"type": "software", "id": "one", "name": "One", "enabled": True,
             "architectures": {"x64": True, "x86": True},
             "download_modes": {"direct": True, "proxy": True, "default": "direct"}},
            {"type": "software", "id": "two", "name": "Two", "enabled": True,
             "architectures": {"x64": False, "x86": True}},
        ]}]}
        stack.enter_context(patch.object(ConfigManager, "load", lambda _self: config(ConfigManager.DEFAULTS)))
        stack.enter_context(patch.object(DownloadConfigManager, "load", lambda _self, **_kw: config(DownloadConfigManager.DEFAULTS)))
        stack.enter_context(patch.object(SoftwareItemsConfigManager, "load", lambda _self: copy.deepcopy(self.data)))
        stack.enter_context(patch.object(UpdateSettingsManager, "load", lambda _self: copy.deepcopy(UpdateSettingsManager.DEFAULTS)))
        stack.enter_context(patch.object(DownloadStateManager, "get_all_entries", return_value={}))
        for cls in (ConfigManager, DownloadConfigManager, SoftwareItemsConfigManager, UpdateSettingsManager, DownloadStateManager):
            stack.enter_context(patch.object(cls, "save", side_effect=AssertionError("Unexpected config write")))
        stack.enter_context(patch.object(SoftwareDownloadPage, "_refresh_completed_package_states"))
        self.page = SoftwareDownloadPage(scale_manager=UiScaleManager(100))
        self.page.resize(1280, 720)
        self.page.show()
        self.flush()
        self.addCleanup(self.dispose_page)
        self.category = next(iter(self.page.category_rows))

    def flush(self):
        """处理布局与延迟销毁事件，不等待实际倒计时。"""
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def dispose_page(self):
        """停止本测试的自动任务并销毁页面，避免跨用例遗留。"""
        self.page._auto_action_coordinator.cancel_all()
        self.page.hide()
        self.page.deleteLater()
        self.flush()

    def test_collapsed_rows_keep_data_without_widgets(self):
        self.assertEqual(len(self.page.rows), 2)
        self.assertEqual(self.page.row_by_id["two"]["current_arch"], "x86")
        for data in self.page.rows:
            self.assertTrue(self.page.table.isRowHidden(data["row"]))
            for column in range(8):
                self.assertIsNone(self.page.table.cellWidget(data["row"], column))
            metadata = self.page.table.item(data["row"], 0).data(Qt.UserRole)
            self.assertEqual(metadata, {"type": "software", "id": data["id"]})

    def test_versions_architecture_and_mode_survive_release_and_theme_scale(self):
        data = self.page.row_by_id["one"]
        row = data["row"]
        self.page._set_row_text(row, 2, "153.5.0", data)
        self.page.toggle_category(self.category)
        combo = self.page.table.cellWidget(row, 4)
        self.assertIsInstance(combo, QComboBox)
        combo.setCurrentText("x86")
        self.page._column_handler.set_temporary_download_mode(data, "proxy")
        old_widgets = [self.page.table.cellWidget(row, column) for column in (0, 1, 2, 4, 5, 6)]
        self.page.toggle_category(self.category)
        self.flush()
        self.assertTrue(all(not isValid(widget) for widget in old_widgets))
        self.page.scale_manager = UiScaleManager(175)
        self.page.apply_scale()
        self.page.set_light_theme(True, force=True)
        self.page.toggle_category(self.category)
        self.flush()
        self.assertEqual(self.page.table.cellWidget(row, 2).text(), "153.5.0")
        self.assertEqual(self.page.table.cellWidget(row, 4).currentText(), "x86")
        self.assertEqual(self.page.table.cellWidget(row, 5).currentData(), "proxy")
        icon = self.page.table.cellWidget(row, 0).findChild(QWidget, "downloadSoftwareIcon")
        self.assertEqual(icon.width(), self.page.scale_manager.px(26))

    def test_hidden_progress_keeps_latest_value_without_allocating_widgets(self):
        data = self.page.row_by_id["one"]
        row = data["row"]
        baseline = len(self.page.findChildren(QWidget))
        for percent in range(100):
            data["progress_percent"] = percent
            data["download_speed"] = 2048
            self.page._set_status(data, STATUS_DOWNLOADING, percent)
        self.assertEqual(len(self.page.findChildren(QWidget)), baseline)
        self.page.toggle_category(self.category)
        bar = self.page.table.cellWidget(row, 6).findChild(QProgressBar)
        self.assertEqual(bar.value(), 9900)
        self.assertIn("2.0 KB/s", bar.format())
        self.page.toggle_category(self.category)
        self.page._set_status(data, STATUS_DONE)
        self.assertIsNone(self.page.table.cellWidget(row, 6))
        self.page.toggle_category(self.category)
        self.assertIsNotNone(self.page.table.cellWidget(row, 6))

    def test_hidden_auto_download_survives_expand_collapse_without_restarting(self):
        data = self.page.row_by_id["one"]
        self.page._auto_download_single = Mock()
        self.page._set_status(data, STATUS_READY_DOWNLOAD)
        coordinator = self.page._auto_action_coordinator
        entry = coordinator._entries["one"]
        coordinator._tick("one")
        self.page.toggle_category(self.category)
        self.page.toggle_category(self.category)
        self.assertIs(coordinator._entries["one"], entry)
        self.assertEqual(entry["remaining"], 9)
        for _ in range(9):
            coordinator._tick("one")
        self.page._auto_download_single.assert_called_once_with("one")

    def test_hidden_architecture_countdown_can_be_cancelled(self):
        data = self.page.row_by_id["one"]
        data["_detected_local_arch"] = "x86"
        self.page._on_arch_mismatch_switch = Mock()
        self.page._set_status(data, STATUS_ARCH_MISMATCH)
        self.assertIn("one", self.page._auto_action_coordinator._entries)
        self.page._cancel_auto_action("one")
        self.assertEqual(data["status"], STATUS_NOT_CHECKED)
        self.assertNotIn("one", self.page._auto_action_coordinator._entries)
        self.assertIsNone(self.page.table.cellWidget(data["row"], 6))
        self.page._on_arch_mismatch_switch.assert_not_called()

    def test_repeated_expand_collapse_releases_widgets_and_rejects_stale_rows(self):
        baseline = len(self.page.findChildren(QWidget))
        for _ in range(20):
            self.page.toggle_category(self.category)
            self.page.toggle_category(self.category)
            self.flush()
        self.assertEqual(len(self.page.findChildren(QWidget)), baseline)
        data = self.page.row_by_id["one"]
        self.page.reload_items()
        self.assertIsNone(self.page._row_for_data(data))
        self.assertIsNot(self.page.row_by_id["one"], data)

    def test_selection_and_edit_use_live_row_instead_of_copied_metadata(self):
        self.page.toggle_category(self.category)
        data = self.page.row_by_id["one"]
        data["current_arch"] = "x86"
        self.page.table.selectRow(data["row"])
        handler = self.page._context_menu_handler
        selected = handler.selected_software_rows()
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0], data)
        with patch.object(handler, "edit_download_item") as edit:
            handler.handle_cell_double_clicked(data["row"], 0)
            edit.assert_called_once_with(data)

    def test_multi_file_popup_is_lazy_and_dies_with_replaced_cell(self):
        from modules.main_pages.download.multi_file_selection import install_multi_file_cell, MultiFileSelectionPopup
        data = self.page.row_by_id["one"]
        row = data["row"]
        result = {"downloads": [{"filename": "one.zip", "url": "one"}, {"filename": "two.zip", "url": "two"}]}
        self.page._check_results["one"] = result
        install_multi_file_cell(self.page, data, result)
        self.assertIsNone(self.page.table.cellWidget(row, 3))
        self.page.toggle_category(self.category)
        cell = self.page.table.cellWidget(row, 3)
        self.assertEqual(self.page.findChildren(MultiFileSelectionPopup), [])
        with patch.object(MultiFileSelectionPopup, "show_below"):
            cell.findChild(QToolButton, "multiFileArrowBtn").click()
        popup = cell.multi_file_selection_popup
        self.assertIs(popup.parentWidget(), cell)
        popup.selector._checks[1].setChecked(True)
        self.assertEqual(data["_selected_multi_download_indexes"], {1})
        self.page.set_light_theme(True, force=True)
        self.assertTrue(popup.selector._light_theme)
        self.page.toggle_category(self.category)
        self.flush()
        self.assertFalse(isValid(popup))
        self.page.toggle_category(self.category)
        self.assertEqual(data["_selected_multi_download_indexes"], {1})
        self.assertGreaterEqual(self.page.table.rowHeight(row), 54)
        install_multi_file_cell(self.page, data, result)
        self.flush()
        self.assertFalse(isValid(popup))
        self.assertEqual(self.page.findChildren(MultiFileSelectionPopup), [])
        self.page._set_row_text(row, 3, "single.zip", data)
        self.flush()
        self.assertIsNone(self.page.table.cellWidget(row, 3))
        self.assertEqual(self.page.table.item(row, 3).text(), "single.zip")

    def test_detection_result_and_failure_reach_hidden_row(self):
        data = self.page.row_by_id["one"]
        row = data["row"]
        result = {"name": "One", "success": True, "network_generation": 0,
                  "has_update": False, "current_version": "1.0", "latest_version": "1.0",
                  "filename": "one.zip", "download_url": "https://fixture.invalid/one.zip",
                  "file_size": 2048}
        self.page._on_check_result("one", result)
        self.assertEqual(data["status"], STATUS_NO_UPDATE)
        self.assertIsNone(self.page.table.cellWidget(row, 2))
        self.page.toggle_category(self.category)
        self.assertEqual(self.page.table.cellWidget(row, 2).text(), "1.0")
        self.assertEqual(self.page.table.item(row, 7).text(), "2 KB")
        self.page.toggle_category(self.category)
        self.page._on_check_result("one", {"success": False, "network_generation": 0,
                                           "name": "One", "error": "fixture failure"})
        self.assertEqual(data["status"], STATUS_CHECK_FAILED)
        self.assertIsNone(self.page.table.cellWidget(row, 6))
        self.page.toggle_category(self.category)
        self.assertIsNotNone(self.page.table.cellWidget(row, 6))

    def test_empty_reload_clears_rows_and_can_load_again(self):
        old = self.page.row_by_id["one"]
        saved = self.data
        self.data = {"items": []}
        self.page.reload_items()
        self.flush()
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertEqual(self.page.row_by_id, {})
        self.assertIsNone(self.page._row_for_data(old))
        self.data = saved
        self.page.reload_items()
        self.assertEqual(len(self.page.rows), 2)
        self.assertTrue(self.page.collapsed_categories)

    def test_scrolling_reuses_expanded_controls_without_rebuilding(self):
        children = self.data["items"][0]["children"]
        template = copy.deepcopy(children[0])
        children[:] = [dict(template, id=f"item-{index}") for index in range(30)]
        self.page.reload_items()
        self.page.toggle_category(self.category)
        self.flush()
        table = self.page.table
        first = self.page.rows[0]
        last = self.page.rows[-1]
        first_widget = table.cellWidget(first["row"], 0)
        self.assertIsNotNone(first_widget)
        last_widget = table.cellWidget(last["row"], 0)
        self.page._set_row_text(last["row"], 2, "updated-offscreen", last)
        with patch.object(self.page._row_builder, "ensure_row_widgets") as build:
            table.scrollToItem(table.item(last["row"], 0))
            self.flush()
            table.scrollToItem(table.item(first["row"], 0))
            self.flush()
            build.assert_not_called()
        self.assertIs(table.cellWidget(first["row"], 0), first_widget)
        self.assertIs(table.cellWidget(last["row"], 0), last_widget)
        self.assertEqual(table.cellWidget(last["row"], 2).text(), "updated-offscreen")

    def test_scroll_and_narrow_window_keep_auto_download_running(self):
        children = self.data["items"][0]["children"]
        children[:] = [dict(copy.deepcopy(children[0]), id=f"item-{index}") for index in range(30)]
        self.page.reload_items()
        self.page.resize(640, 480)
        self.page.toggle_category(self.category)
        self.flush()
        first = self.page.rows[0]
        last = self.page.rows[-1]
        self.page._auto_download_single = Mock()
        self.page._set_status(first, STATUS_READY_DOWNLOAD)
        coordinator = self.page._auto_action_coordinator
        entry = coordinator._entries[first["id"]]
        self.page.table.scrollToItem(self.page.table.item(last["row"], 0))
        self.flush()
        self.assertIsNotNone(self.page.table.cellWidget(first["row"], 0))
        self.assertIsNotNone(self.page.table.cellWidget(first["row"], 6))
        self.assertIs(coordinator._entries[first["id"]], entry)
        for _ in range(10):
            coordinator._tick(first["id"])
        self.page._auto_download_single.assert_called_once_with(first["id"])
        self.page.table.verticalScrollBar().setValue(0)
        self.flush()
        first_widget = self.page.table.cellWidget(first["row"], 0)
        self.page.resize(1280, 900)
        self.flush()
        self.assertIs(self.page.table.cellWidget(first["row"], 0), first_widget)

    def test_paused_multi_file_restore_does_not_require_visible_controls(self):
        downloads = [{"filename": "one.zip", "url": "https://fixture.invalid/one.zip"},
                     {"filename": "two.zip", "url": "https://fixture.invalid/two.zip"}]
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "one.zip").write_bytes(b"partial")
            (Path(directory) / "one.zip.aria2").write_bytes(b"fixture")
            info = {"save_dir": directory, "filename": "one.zip", "url": downloads[0]["url"],
                    "progress": 25, "multi_downloads": downloads,
                    "multi_all_downloads": downloads, "multi_download_index": 0}
            with patch.object(self.page.state_manager, "get_all_entries", return_value={"one": info}):
                self.page._restore_paused_states()
            data = self.page.row_by_id["one"]
            self.assertEqual(data["status"], STATUS_PAUSED)
            self.assertEqual(data["_multi_downloads"], downloads)
            self.assertIsNone(self.page.table.cellWidget(data["row"], 6))
            self.page.toggle_category(self.category)
            self.assertIsNotNone(self.page.table.cellWidget(data["row"], 3))
            self.assertIsNotNone(self.page.table.cellWidget(data["row"], 6))


if __name__ == "__main__":
    unittest.main()
