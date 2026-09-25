"""设置信息过滤、状态表头与运行中身份保持的离屏回归。"""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from modules.crack_services import test_ungrouped_targets as fixtures
from modules.crack_services.background_job import CrackBackgroundJob
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu
from .diagnostic_display import format_settings_diagnostic


WSL = (
    "If you are using WSL2 you can use CUDA instead of OpenCL.\n"
    "Users must not install any NVIDIA GPU Linux driver within WSL 2\n"
    "For all details: https://docs.nvidia.com/cuda/wsl-user-guide/index.html\n\n"
    "TLDR; go to https://developer.nvidia.com/cuda-downloads and follow this path:\n"
    "  Linux -> Architecture -> Distribution -> Version -> deb (local)\n"
    "Follow the installation Instructions on the website."
)
BEFORE = "CUDA SDK Toolkit not installed or incorrectly installed.\nFalling back to OpenCL runtime.\n"
AFTER = "OpenCL Info:\nBackend Device ID #1\nType...........: GPU\nName...........: Synthetic GPU\nSpeed.#1.........: 123.4 kH/s\nUnknown Linux CUDA diagnostic\n"


class DiagnosticDisplayTests(unittest.TestCase):
    def test_exact_boundaries_and_line_endings(self):
        for newline in ("\n", "\r\n"):
            for indent in ("", "  \t"):
                block = newline.join(indent + line for line in WSL.splitlines())
                before, after = BEFORE.replace("\n", newline), AFTER.replace("\n", newline)
                self.assertEqual(format_settings_diagnostic(before + block + newline + after), before + after)
                self.assertEqual(format_settings_diagnostic(before + block), before)
                self.assertEqual(format_settings_diagnostic(block), "")

    def test_absent_incomplete_and_unknown_blocks_unchanged(self):
        for text in ("", BEFORE + AFTER, WSL.rsplit("\n", 1)[0],
                     WSL.replace("within WSL 2", "within WSL 3"),
                     WSL + " unexpected same-line diagnostic"):
            self.assertEqual(format_settings_diagnostic(text), text)

    def test_filtered_heading_does_not_claim_original_text(self):
        for heading in ("原始诊断：", "探测原文："):
            raw = heading + "\r\n" + WSL + "\n" + AFTER + "unknown 探测原文： suffix"
            self.assertEqual(format_settings_diagnostic(raw),
                             "诊断信息：\r\n" + AFTER + "unknown 探测原文： suffix")

    def test_real_service_page_render_dispose_and_rebuild(self):
        from modules.capture_services.capture_service import CaptureService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            manager = fixtures.CaptureSettingsManager(Path(directory) / "settings.json")
            capture, service = CaptureService(), fixtures.CrackService()
            messages = []
            service.settingsMessageGenerated.connect(lambda *args: messages.append(args))
            with patch("subprocess.Popen", side_effect=AssertionError("No external processes")):
                for _ in range(2):
                    page = PacketCapturePage(capture, settings_manager=manager, crack_service=service)
                    try:
                        app.processEvents()
                        panel = page.crack_settings_info_panel
                        for kind in ("probe", "benchmark"):
                            panel.clear()
                            job = CrackBackgroundJob(kind, ())
                            raw = BEFORE + WSL + "\n" + AFTER
                            job.result = ("7.1.2", (), (raw,)) if kind == "probe" else (0, raw)
                            original = job.result
                            service._background_job = job
                            service._on_background_done(job)
                            rendered = panel.info_box.toPlainText()
                            self.assertNotIn("WSL", rendered)
                            self.assertIn(BEFORE, rendered)
                            self.assertIn(AFTER.rstrip(), rendered)
                            self.assertIn(raw, messages[-1][0])
                            self.assertEqual(job.result, original)
                            job.deleteLater()
                        page.dispose()
                        frozen = panel.info_box.toPlainText()
                        service.settingsMessageGenerated.emit("after dispose", "error")
                        self.assertEqual(panel.info_box.toPlainText(), frozen)
                    finally:
                        page.close()
                        page.deleteLater()
                        app.sendPostedEvents(None, QEvent.DeferredDelete)
                capture.deleteLater()
                service.deleteLater()
                app.sendPostedEvents(None, QEvent.DeferredDelete)


class StatusSortingTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.UngroupedTargetsTests.setUpClass.__func__)
    setUp = fixtures.UngroupedTargetsTests.setUp
    tearDown = fixtures.UngroupedTargetsTests.tearDown

    def click_header(self, column):
        header = self.tree.header()
        QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier,
                         QPoint(header.sectionViewportPosition(column) + 12, header.height() // 2))

    def assert_sorted(self, descending):
        targets = {t.target_id: t for t in self.service.snapshot.targets}
        rows = []
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item.data(0, Qt.UserRole) in targets:
                rows.append(item)
        groups = [rows, [self.tree._items["g"].child(i) for i in range(self.tree._items["g"].childCount())]]
        for items in groups:
            statuses = [targets[item.data(0, Qt.UserRole)].status for item in items]
            self.assertEqual(statuses, sorted(statuses, reverse=descending))
        for number, target in enumerate(self.tree._targets, 1):
            item = self.tree._items[target.target_id]
            self.assertEqual(item.text(0), str(number))
            self.assertEqual(item.checkState(1), Qt.Checked if target.selected else Qt.Unchecked)

    def test_click_both_directions_privacy_and_row_action(self):
        self.tree.setCurrentItem(self.tree._items["2"])
        for descending in (False, True):
            self.click_header(1)
            self.assert_sorted(descending)
            self.assertEqual(self.tree.header().sortIndicatorOrder(),
                             Qt.DescendingOrder if descending else Qt.AscendingOrder)
            self.assertEqual(self.tree.selected_target_ids(), ("2",))
            self.assertEqual(self.tree.currentItem().data(0, Qt.UserRole), "2")
            self.assertEqual(self.work._display_hash, str(self.root / "2"))
        before = self.service.snapshot
        for column in (0, 2, 3, 5):
            self.click_header(column)
            self.assertEqual(self.service.snapshot, before)
        exported = []
        self.work.exportTargets.connect(exported.append)
        def menu_factory(parent, _light):
            menu = QMenu(parent)
            menu.exec = lambda _pos: next(a for a in menu.actions() if a.text().startswith("导出包"))
            return menu
        with patch("modules.dialog_theme.create_themed_menu", menu_factory):
            self.tree._open_menu(self.tree.visualItemRect(self.tree._items["4"]).center())
        self.assertEqual(exported, [("4",)])

    def test_manual_drag_clears_display_sort(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QPointF
        self.click_header(1)
        self.tree.clearSelection()
        self.tree._items["1"].setSelected(True)
        event = SimpleNamespace(source=lambda: self.tree,
            position=lambda: QPointF(10, self.tree.viewport().height() - 3),
            setDropAction=lambda _action: None, accept=lambda: None)
        self.tree.dropEvent(event)
        self.assertEqual(self.tree._sort_column, -1)
        self.assertFalse(self.tree.header().isSortIndicatorShown())
        self.assertIsNone(self.tree._items["1"].parent())
        self.assertEqual(self.service.snapshot.root_order[-1], "1")
        self.assertEqual(self.tree.topLevelItem(self.tree.topLevelItemCount() - 1).data(0, Qt.UserRole), "1")

    def test_running_updates_sort_display_without_mutating_queue(self):
        self.service.snapshot = replace(self.service.snapshot, task_state="running", current_index=1)
        self.work.apply_snapshot(self.service.snapshot)
        self.tree.setCurrentItem(self.tree._items["2"])
        nodes = dict(self.tree._items)
        for descending in (False, True):
            before = self.service.snapshot
            with patch.object(self.service, "_persist_targets") as persist:
                self.click_header(1)
                self.assert_sorted(descending)
                self.assertEqual(self.service.snapshot, before)
                persist.assert_not_called()
            self.service.snapshot = replace(before, targets=tuple(
                replace(t, status="running" if descending else "exhausted", found_dictionary="updated")
                if t.target_id == "1" else t for t in before.targets))
            self.service.snapshotChanged.emit(self.service.snapshot)
            self.assert_sorted(descending)
            self.assertEqual(self.tree._items["1"].text(5), "updated")
            self.assertEqual(self.tree.selected_target_ids(), ("2",))
            self.assertTrue(all(self.tree._items[key] is item for key, item in nodes.items()))
            self.assertEqual([t.target_id for t in before.targets], [t.target_id for t in self.service.snapshot.targets])
            self.assertEqual(self.service.snapshot.current_index, before.current_index)


if __name__ == "__main__":
    unittest.main()
