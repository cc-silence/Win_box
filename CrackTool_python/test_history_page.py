"""History UI and import button regressions using temporary user and mirror stores."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from dataclasses import replace
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QMenu
import test_independence as fixture
from modules.crack_services.models import CrackTarget, TargetGroup
from modules.crack_services.test_import_duplicates import record
from modules.main_pages.packet_capture.crack.history_page import CrackHistoryPage


class HistoryPageTests(unittest.TestCase):
    setUpClass = classmethod(fixture.IndependenceTests.setUpClass.__func__)
    setUp = fixture.IndependenceTests.setUp
    tearDown = fixture.IndependenceTests.tearDown

    def seed(self, suffix="55", group="folder", password=""):
        target = CrackTarget(target_id="id-" + suffix, hash_file=str(self.root / ("work-" + suffix + ".22000")),
            source=str(self.root / "original.cap"), ssid="Fixture-" + suffix,
            ssid_hex=("Fixture-" + suffix).encode().hex(), bssid="A4:11:22:33:44:" + suffix,
            status="cracked" if password else "exhausted", group_id=group, completed_preset_ids=("p",))
        self.service.history.record_completed(target, TargetGroup(group, "Captured folder") if group else None,
                                              password, False, {"p": "Saved preset"})
        return target

    def open_history(self):
        tabs = self.window.page.crack_tab
        tabs.tabs.setCurrentIndex(tabs.TAB_KEYS.index("history"))
        self.app.processEvents()
        return tabs._pages["history"]

    def test_default_status_ascending_survives_refresh_and_manual_toggle(self):
        self.seed("55")
        self.seed("56", password="fixture")
        self.seed("57", group="")
        self.seed("58", group="", password="fixture")
        table = self.open_history().table
        def statuses(parent=None):
            items = ([parent.child(i) for i in range(parent.childCount())] if parent is not None
                     else [table.topLevelItem(i) for i in range(table.topLevelItemCount())])
            mapping = {target.target_id: target.status for target in table._targets}
            return [mapping[item.data(0, Qt.UserRole)] for item in items if item.data(0, Qt.UserRole) in mapping]
        self.assertEqual(table.header().sortIndicatorSection(), 1)
        self.assertEqual(table.header().sortIndicatorOrder(), Qt.AscendingOrder)
        group = table.topLevelItem(0)
        self.assertEqual(statuses(group), ["cracked", "exhausted"])
        self.assertEqual(statuses(), ["cracked", "exhausted"])
        self.seed("59", group="", password="fixture")
        self.assertEqual(statuses(), ["cracked", "cracked", "exhausted"])
        table._sort_clicked(1)
        self.assertEqual(statuses(), ["exhausted", "cracked", "cracked"])
        self.seed("60", group="")
        self.assertEqual(statuses(), ["exhausted", "exhausted", "cracked", "cracked"])

    def test_shared_table_group_password_and_all_scale_themes(self):
        self.seed(password="secret")
        self.seed("56", group="")
        page = self.open_history()
        table = page.table
        self.assertEqual(sum(not table.isColumnHidden(i) for i in range(table.columnCount())), 6)
        self.assertTrue(table.isColumnHidden(6))
        self.assertEqual(len(table._targets), 2)
        first = table._targets[0]
        self.assertEqual(table._items[first.target_id].text(4), "secret")
        self.assertEqual(table._items[first.target_id].text(6), "Saved preset")
        self.assertTrue(table.read_only)
        self.assertFalse(table.acceptDrops())
        self.assertFalse(table.dragEnabled())
        for item in table._items.values():
            self.assertFalse(item.flags() & Qt.ItemIsUserCheckable)
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
        for light in (True, False):
            self.window.light_theme = light
            for scale in (100, 125, 150, 175):
                self.window.set_appearance(scale, "default", "ask")
                self.app.processEvents()
                self.assertGreaterEqual(table.columnWidth(0), round(40 * scale / 100))
                self.assertTrue(page.clear_button.isEnabled())
                self.assertFalse(table.dragEnabled())
                self.assertTrue(page.isVisible())
            self.window.set_appearance(100, "default", "ask")
            self.window.resize(1280, 720)
            self.app.processEvents()
            Path("build/ui-review").mkdir(parents=True, exist_ok=True)
            self.window.grab().save("build/ui-review/history-" + str(light) + ".png")

    def test_folder_context_delete_never_removes_active_queue_or_source(self):
        target = self.seed()
        Path(target.source).write_bytes(b"original")
        self.service.snapshot = replace(self.service.snapshot, targets=(target,))
        page = self.open_history()
        group = page.table.topLevelItem(0)
        position = page.table.visualItemRect(group).center()
        def factory(*args):
            menu = QMenu(page.table)
            menu.exec = lambda _position: menu.actions()[0]
            return menu
        with patch("modules.main_pages.packet_capture.crack.history_page.create_themed_menu", side_effect=factory), patch("modules.main_pages.packet_capture.crack.history_page.ConfirmDialog.exec", return_value=1):
            page.table._open_menu(position)
        self.assertEqual(self.service.history.records, ())
        self.assertEqual(self.service.snapshot.targets, (target,))
        self.assertEqual(Path(target.source).read_bytes(), b"original")

    def test_clear_confirmation_preserves_new_completions(self):
        self.seed()
        page = self.open_history()
        def confirm():
            self.seed("56", group="")
            return 1
        with patch("modules.main_pages.packet_capture.crack.history_page.ConfirmDialog.exec", side_effect=confirm):
            page.clear_button.click()
        self.assertEqual(len(self.service.history.records), 1)
        self.assertEqual(self.service.history.records[0]["bssid"], "A4:11:22:33:44:56")

    def test_delete_cancel_and_storage_error_keep_records(self):
        self.seed()
        page = self.open_history()
        with patch("modules.main_pages.packet_capture.crack.history_page.ConfirmDialog.exec", return_value=0):
            page.clear_button.click()
        self.assertEqual(len(self.service.history.records), 1)
        with patch("modules.main_pages.packet_capture.crack.history_page.ConfirmDialog.exec", return_value=1), patch.object(self.service.history.store, "save", side_effect=OSError("disk full")), patch("modules.main_pages.packet_capture.crack.history_page.MessageDialog.exec", return_value=1):
            page.clear_button.click()
        self.assertEqual(len(self.service.history.records), 1)

    def finish_import(self):
        deadline = time.monotonic() + 8
        while self.service.has_activity and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.002)
        self.assertFalse(self.service.has_activity)

    def test_both_import_buttons_open_dialog_and_import(self):
        page = self.window.page
        tools = page.crack_tab.work_page.tools
        source = self.root / "input.22000"
        source.write_text(record(), encoding="ascii")
        folder = self.root / "folder"
        folder.mkdir()
        (folder / "other.22000").write_text(record(b"Other"), encoding="ascii")
        with patch.object(self.service, "work_dir", return_value=self.root / "work"):
            with patch("modules.main_pages.crack_tool_page.QFileDialog.getOpenFileNames", return_value=([str(source)], "")) as dialog:
                tools.import_button.click()
                self.finish_import()
                dialog.assert_called_once()
                self.assertEqual(len(self.service.snapshot.targets), 1)
            with patch("modules.main_pages.crack_tool_page.QFileDialog.getExistingDirectory", return_value=str(folder)) as dialog:
                tools.import_folder_button.click()
                self.finish_import()
                dialog.assert_called_once()
                self.assertEqual(len(self.service.snapshot.targets), 2)
                self.assertEqual(len(self.service.snapshot.groups), 1)

    def test_picker_uses_existing_saved_location_or_downloads(self):
        page = self.window.page
        page.settings["crack"]["import_dir"] = str(self.root)
        self.assertEqual(page._crack_import_start_dir(), str(self.root))
        page.settings["crack"]["import_dir"] = str(self.root / "missing")
        with patch("modules.config_manager.user_downloads_dir", return_value=self.root):
            self.assertEqual(page._crack_import_start_dir(), str(self.root))
        with patch("modules.main_pages.crack_tool_page.QFileDialog.getOpenFileNames", return_value=([], "")), patch.object(self.service, "prepare_import_async") as prepare:
            page.crack_tab.work_page.tools.import_button.click()
            prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
