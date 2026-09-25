"""Isolated UI privacy regressions; never reads the user's task files."""
import unittest
from dataclasses import replace
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QLineEdit, QTextEdit
import test_independence as fixtures
from modules.crack_services.models import CrackTarget, CrackProgress, TargetGroup
from modules.capture_services.privacy_mask import MASKED_TEXT
from modules.common_widgets.common_dialogs import MessageDialog
from modules.main_pages.packet_capture.crack.result_dialog import CrackResultDialog
from modules.main_pages.packet_capture.crack.ssid_dialog import SsidConfirmDialog


class DisplayPrivacyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.IndependenceTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.IndependenceTests()
        self.fixture.setUp()
        self.window = self.fixture.window
        self.service = self.fixture.service
        self.privacy = self.window.display_privacy
        self.tabs = self.window.page.crack_tab
        self.work = self.tabs.work_page
        self.target = CrackTarget(target_id="synthetic-id", ssid="Lab-network",
            bssid="12:34:56:78:9A:BC", source="C:/synthetic/Lab-network.cap",
            hash_file="synthetic.22000", group_id="folder",
            note="Lab-network 12:34:56:78:9A:BC")
        self.privacy.register_targets((self.target,))

    def tearDown(self):
        self.fixture.tearDown()
        self.fixture.doCleanups()

    def toggle(self):
        QTest.mouseClick(self.window.privacy_button, Qt.LeftButton)
        self.fixture.app.processEvents()

    def test_button_tables_lazy_history_and_manual_masks(self):
        self.assertFalse(self.privacy.enabled)
        work = self.work.targets
        work.set_targets((self.target,), groups=(TargetGroup("folder", "Lab-network"),))
        work.set_masked(True, False)
        saved_masks = work.mask_state().copy()
        self.toggle()
        self.assertTrue(self.privacy.enabled)
        self.assertTrue(self.window.privacy_button.isChecked())
        self.tabs.tabs.setCurrentIndex(self.tabs.TAB_KEYS.index("history"))
        history = self.tabs._pages["history"].table
        history.set_targets((self.target,), groups=(TargetGroup("folder", "Lab-network"),))
        for table in (work, history):
            for column in (2, 3):
                table._on_eye_clicked(column)
                self.assertEqual(table._items[self.target.target_id].text(column), MASKED_TEXT)
                self.assertEqual(table._items[self.target.target_id].toolTip(column), MASKED_TEXT)
            self.assertNotIn(self.target.ssid, table._items["folder"].text(0))
            self.assertNotIn(self.target.ssid, table._items[self.target.target_id].toolTip(1))
        self.assertEqual(work.mask_state(), saved_masks)
        self.assertEqual(self.target.ssid, "Lab-network")
        self.toggle()
        self.assertEqual(work._items[self.target.target_id].text(2), self.target.ssid)
        self.assertEqual(work._items[self.target.target_id].text(3), MASKED_TEXT)
        self.assertEqual(history._items[self.target.target_id].text(3), self.target.bssid)

    def test_existing_new_logs_dialogs_and_progress(self):
        panel = self.window.page.crack_info_panel
        panel.clear()
        raw = self.target.ssid + " " + self.target.bssid
        panel.append_info(raw, "warning")
        short = MessageDialog("Duplicate", raw, self.window)
        long = MessageDialog("Duplicates", "Current imported: " + raw + "\nPrevious completed: " + raw, self.window)
        result = CrackResultDialog(self.target.ssid, "example-password", "C:/results/Lab-network.txt", self.window)
        progress = CrackProgress(title=raw, detail=raw)
        self.service.snapshot = replace(self.service.snapshot,
            targets=(replace(self.target, group_id="", progress=progress),), current_index=0,
            progress=progress)
        self.service.snapshotChanged.emit(self.service.snapshot)
        self.toggle()
        self.assertNotIn(self.target.ssid, panel.info_box.toPlainText())
        self.assertNotIn(self.target.bssid, panel.info_box.toPlainText())
        self.assertIn("Current imported", long.findChild(QTextEdit).toPlainText())
        self.assertIn("Previous completed", long.findChild(QTextEdit).toPlainText())
        for dialog in (short, long, result):
            for label in dialog.findChildren(QLabel):
                self.assertNotIn(self.target.ssid, label.text())
                self.assertNotIn(self.target.bssid, label.text())
        self.assertIn(MASKED_TEXT, self.work.progress.progress_bar.toolTip())
        self.assertEqual(self.work._status_values["target"].text(), MASKED_TEXT)
        self.assertNotIn(self.target.ssid, self.work.progress.progress_bar.toolTip())
        later = replace(self.target, ssid="New-network", target_id="later")
        self.service.importIdentitiesReady.emit(((later,), ("Skipped-network",)))
        panel.append_info(later.ssid + " " + later.bssid + " Skipped-network")
        self.assertNotIn("Skipped-network", panel.info_box.toPlainText())
        self.assertNotIn(later.ssid, panel.info_box.toPlainText())
        cursor = panel.info_box.textCursor()
        cursor.select(QTextCursor.Document)
        self.assertNotIn(later.ssid, cursor.selectedText())
        self.toggle()
        self.assertIn(self.target.ssid, panel.info_box.toPlainText())
        self.assertIn(later.ssid, panel.info_box.toPlainText())
        self.assertEqual(self.work.progress.progress_bar.toolTip(), raw)
        panel.clear()
        self.toggle()
        self.assertEqual(panel.info_box.toPlainText(), "")
        for dialog in (short, long, result):
            dialog.deleteLater()

    def test_mac_variants_input_and_log_retention(self):
        self.toggle()
        for mac in ("12:34:56:78:9a:bc", "12-34-56-78-9A-BC", "1234.5678.9abc", "123456789abc"):
            self.assertEqual(self.privacy.text(mac), MASKED_TEXT)
        self.assertEqual(self.privacy.text("ordinary diagnostic 123"), "ordinary diagnostic 123")
        dialog = SsidConfirmDialog(["C:/synthetic/Lab-network.cap"], self.window)
        edit = next(iter(dialog.edits.values()))
        self.assertEqual(edit.echoMode(), QLineEdit.Password)
        edit.setText("Changed-network")
        self.assertEqual(next(iter(dialog.ssid_map().values())), "Changed-network")
        self.assertEqual(self.privacy.text("Changed-network"), MASKED_TEXT)
        for label in dialog.findChildren(QLabel):
            self.assertNotIn("Lab-network", label.text())
        panel = self.window.page.crack_info_panel
        panel.clear()
        panel.append_info("\n".join(str(i) for i in range(2010)))
        self.assertEqual(len(panel._entries), 2000)
        self.toggle()
        self.assertEqual(panel.info_box.document().blockCount(), 2000)
        self.assertEqual(panel.info_box.toPlainText().splitlines()[0], "10")
        self.assertEqual(edit.echoMode(), QLineEdit.Normal)
        dialog.deleteLater()

    def test_lock_icon_all_scales_and_themes(self):
        button = self.window.privacy_button
        for light in (True, False):
            self.window.light_theme = light
            for scale in (100, 125, 150, 175):
                self.window.set_appearance(scale, "default", "ask")
                self.assertEqual(button.iconSize().width(), round(20 * scale / 100))
                unlocked = button.icon().pixmap(button.iconSize()).toImage()
                self.assertFalse(unlocked.isNull())
                self.toggle()
                locked = button.icon().pixmap(button.iconSize()).toImage()
                self.assertFalse(locked.isNull())
                self.assertNotEqual(unlocked, locked)
                self.toggle()


if __name__ == "__main__":
    unittest.main()
