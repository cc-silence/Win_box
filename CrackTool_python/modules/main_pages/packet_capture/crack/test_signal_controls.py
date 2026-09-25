"""信号清理确认和连续拖动的定向回归，不启动主窗口或计算进程。"""

import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.crack_services import test_ungrouped_targets as fixtures
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QStyle, QStyleOptionComboBox
from modules.main_pages.packet_capture_page import PacketCapturePage
from .crack_work_page import CrackWorkPage


class SignalControlsTests(unittest.TestCase):
    """复用临时状态存储验证真实按钮和分隔条事件。"""

    setUpClass = classmethod(fixtures.UngroupedTargetsTests.setUpClass.__func__)
    setUp = fixtures.UngroupedTargetsTests.setUp
    tearDown = fixtures.UngroupedTargetsTests.tearDown

    def test_three_cleanup_buttons_require_confirmation_and_respect_busy(self):
        service = SimpleNamespace(is_busy=False, snapshot=self.service.snapshot,
                                  reset_targets=Mock(), clear_finished=Mock(return_value=1))
        host = SimpleNamespace(crack_service=service, crack_info_panel=Mock(), _save_crack_settings=Mock())
        host._clear_finished_crack_targets = lambda status: PacketCapturePage._clear_finished_crack_targets(host, status)
        self.work.tools.actionRequested.connect(lambda action: PacketCapturePage._handle_crack_action(host, action))
        for button, method, expected in (
                (self.work.tools.reset_button, service.reset_targets, ("4",)),
                (self.work.tools.remove_cracked_button, service.clear_finished, "cracked"),
                (self.work.tools.remove_exhausted_button, service.clear_finished, "exhausted")):
            with self.subTest(button=button.text()), patch("modules.main_pages.packet_capture_page.ConfirmDialog") as dialog:
                dialog.Accepted = 1
                dialog.return_value.exec.return_value = 0
                button.click()
                method.assert_not_called()
                dialog.return_value.exec.return_value = 1
                button.click()
                method.assert_called_once_with(expected)
                method.reset_mock()
                service.is_busy = True
                button.click()
                method.assert_not_called()
                service.is_busy = False
        self.work.tools.set_state("running", has_targets=True)
        self.assertTrue(all(not button.isEnabled() for button in (
            self.work.tools.reset_button, self.work.tools.remove_cracked_button,
            self.work.tools.remove_exhausted_button)))

    def test_drag_height_saves_once_after_release(self):
        work = CrackWorkPage(self.service, QLabel("Information"))
        try:
            work.resize(1100, 760)
            work.show()
            self.app.processEvents()
            handle = work.left_splitter.handle(1)
            save = Mock()
            work.splitterChanged.connect(save)
            before = work.splitter_sizes()
            origin = handle.mapToGlobal(handle.rect().center())
            QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, handle.rect().center())
            timings = []
            for offset in range(2, 82, 2):
                global_point = origin + QPoint(0, -offset)
                event = QMouseEvent(QEvent.MouseMove, QPointF(handle.mapFromGlobal(global_point)),
                                   QPointF(global_point), Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
                started = time.perf_counter()
                self.app.sendEvent(handle, event)
                self.app.processEvents()
                timings.append(time.perf_counter() - started)
            save.assert_not_called()
            self.assertNotEqual(work.splitter_sizes(), before)
            QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, handle.rect().center())
            save.assert_called_once_with()
            print(f"splitter: 40 moves, maximum event {max(timings) * 1000:.1f} ms, one save")
        finally:
            self.service.snapshotChanged.disconnect(work.apply_snapshot)
            work.close()
            work.deleteLater()

    def test_group_view_save_failure_restores_all_without_structure_changes(self):
        before = self.service.snapshot
        changed = Mock()
        self.service.targetsChanged.connect(changed)
        with patch.object(self.service._state_store, "save", side_effect=PermissionError("read only")):
            self.tree.set_all_groups_expanded(False)
        self.assertEqual(self.service.snapshot.groups, before.groups)
        self.assertIs(self.service.snapshot.targets, before.targets)
        self.assertTrue(self.tree._items["g"].isExpanded())
        changed.assert_not_called()

    def test_expansion_save_error_does_not_stop_queue_or_poison_state(self):
        previous = self.service.snapshot
        self.service.snapshot = replace(previous, task_state="running")
        self.service._worker = Mock()
        worker = self.service._worker
        messages = []
        self.service.messageGenerated.connect(lambda *message: messages.append(message))
        try:
            self.work.apply_snapshot(self.service.snapshot)
            with patch.object(self.service._state_store, "save", side_effect=PermissionError("access denied")):
                self.tree._items["g"].setExpanded(False)
            self.assertEqual(self.service._state_error, "")
            self.assertEqual(self.service.snapshot.task_state, "running")
            self.assertEqual(self.service.snapshot.groups, previous.groups)
            self.assertTrue(self.tree._items["g"].isExpanded())
            worker.runner_request_stop.assert_not_called()
            self.assertEqual(messages[-1][1], "warning")
            self.tree._items["g"].setExpanded(False)
            self.assertFalse(self.service.snapshot.groups[0].expanded)
            self.assertFalse(self.service._state_store.load_state()["groups"][0]["expanded"])
            worker.runner_request_stop.assert_not_called()
        finally:
            self.service._worker = None
            self.service.snapshot = replace(self.service.snapshot, task_state="idle")

    def test_partial_group_indicator_uses_theme_partial_fill(self):
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        self.service.set_target_selected("1", False)
        group = self.tree._items["g"]
        self.assertEqual(group.checkState(0), Qt.PartiallyChecked)
        for light, fill, border in ((False, "#3d7da8", "#4a8db7"), (True, "#b8d4f0", "#7eaed2")):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            self.tree.set_light_theme(light)
            self.app.processEvents()
            rect = self.tree.checkbox_paint.indicator_rect(self.tree.indexFromItem(group, 0))
            image = self.tree.viewport().grab().toImage()
            ratio = image.devicePixelRatio()
            center = rect.center()
            self.assertEqual(image.pixelColor(round(center.x() * ratio), round(center.y() * ratio)).name(), fill)
            colors = {image.pixelColor(x, y).name()
                      for x in range(round(rect.left() * ratio), round((rect.right() + 1) * ratio))
                      for y in range(round(rect.top() * ratio), round((rect.bottom() + 1) * ratio))}
            self.assertIn(border, colors)
            self.assertEqual(group.checkState(0), Qt.PartiallyChecked)

    def test_import_refresh_during_parent_repaint_freeze_restores_table(self):
        self.work.setUpdatesEnabled(False)
        try:
            new_target = replace(self.targets[1], target_id="new-import", hash_file=str(self.root / "new"))
            self.assertTrue(self.service._commit_structure(targets=(*self.targets, new_target)))
        finally:
            self.work.setUpdatesEnabled(True)
        self.app.processEvents()
        self.assertTrue(self.tree.updatesEnabled())
        self.assertFalse(self.tree.testAttribute(Qt.WA_ForceUpdatesDisabled))
        item = self.tree._items["new-import"]
        self.tree.scrollToItem(item)
        self.app.processEvents()
        self.assertTrue(self.tree.viewport().rect().intersects(self.tree.visualItemRect(item)))

    def test_explicit_repaint_freeze_is_preserved(self):
        self.tree.setUpdatesEnabled(False)
        try:
            self.tree.set_targets(self.service.snapshot.targets, groups=self.service.snapshot.groups,
                                  root_order=self.service.snapshot.root_order)
            self.assertFalse(self.tree.updatesEnabled())
            self.assertTrue(self.tree.testAttribute(Qt.WA_ForceUpdatesDisabled))
        finally:
            self.tree.setUpdatesEnabled(True)

    def test_pause_cancel_same_row_with_readable_spacing(self):
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        tools = self.work.tools
        for light in (False, True):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            self.work.setFixedSize(1100, 620)
            self.app.processEvents()
            self.assertEqual(tools.pause_button.y(), tools.stop_button.y())
            self.assertLess(tools.pause_button.geometry().right(), tools.stop_button.x())
            for upper, lower in ((tools.import_button, tools.import_folder_button),
                                 (tools.import_folder_button, tools.start_button),
                                 (tools.start_button, tools.pause_button)):
                self.assertGreaterEqual(lower.y() - upper.geometry().bottom() - 1, 7)
            self.assertGreaterEqual(tools.pause_button.width(), tools.pause_button.minimumSizeHint().width())
            self.assertGreaterEqual(tools.stop_button.width(), tools.stop_button.minimumSizeHint().width())
        received = []
        tools.actionRequested.connect(received.append)
        tools.set_state("running", has_targets=True)
        tools.stop_button.click()
        self.assertEqual(received, ["stop"])

    def test_preset_and_completion_rows_are_compact_and_readable(self):
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        tools = self.work.tools
        for light in (False, True):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            self.work.setFixedSize(1100, 600)
            self.app.processEvents()
            self.assertFalse(tools.preset_combo.parentWidget().findChildren(QLabel))
            for combo, title in ((tools.preset_combo, None), (tools.after_combo, "完成后动作")):
                group = combo.parentWidget()
                if title:
                    label = next(item for item in group.findChildren(QLabel) if item.text() == title)
                    self.assertEqual(label.geometry().center().y(), combo.geometry().center().y())
                    self.assertLess(label.geometry().right(), combo.x())
                option = QStyleOptionComboBox()
                combo.initStyleOption(option)
                text_rect = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo)
                self.assertGreaterEqual(text_rect.width(), combo.fontMetrics().horizontalAdvance(combo.currentText()))
            self.assertIs(tools.open_dir_button.parentWidget(), tools.after_combo.parentWidget())
            self.assertLess(tools.after_combo.geometry().bottom(), tools.open_dir_button.y())
            self.assertGreaterEqual(tools.pause_button.y() - tools.start_button.geometry().bottom() - 1, 7)

    def test_cleanup_toolbar_fits_both_themes(self):
        styles = fixtures.CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            self.work.setStyleSheet(styles._capture_stylesheet(light))
            self.work.setFixedSize(1100, 620)
            self.app.processEvents()
            tools = self.work.tools
            for button in (tools.reset_button, tools.remove_cracked_button,
                           tools.remove_exhausted_button, tools.open_dir_button):
                self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())
                self.assertLessEqual(button.mapTo(self.work, button.rect().bottomRight()).y(),
                                     self.work.height())

    def test_expansion_reuses_records_only_for_unchanged_targets(self):
        with patch.object(self.service, "saved_targets_snapshot", wraps=self.service.saved_targets_snapshot) as serialize:
            self.assertTrue(self.service.set_group_expanded("g", False))
            serialize.assert_not_called()
            previous = self.service.snapshot.targets
            self.service.snapshot = replace(self.service.snapshot,
                targets=(replace(previous[0], note="new progress"), *previous[1:]))
            self.assertTrue(self.service.set_group_expanded("g", True))
            serialize.assert_called_once_with()
        saved = self.service._state_store.load_state()
        self.assertEqual(saved["targets"][0]["note"], "new progress")

    def test_group_expansion_with_many_signals_preserves_rows_and_one_save(self):
        targets = tuple(replace(self.targets[1], target_id=f"many-{i}",
                                hash_file=str(self.root / f"many-{i}")) for i in range(1000))
        self.assertTrue(self.service._commit_structure(targets=(*self.targets, *targets)))
        self.app.processEvents()
        rows = dict(self.tree._items)
        changed = Mock()
        self.service.targetsChanged.connect(changed)
        timings = []
        persistence = []
        original_persist = self.service._persist_targets
        def persist(**kwargs):
            started = time.perf_counter()
            result = original_persist(**kwargs)
            persistence.append(time.perf_counter() - started)
            return result
        with patch.object(self.tree, "_fill_row", wraps=self.tree._fill_row) as fill, \
                patch.object(self.service, "_persist_targets", side_effect=persist), \
                patch.object(self.service._state_store, "save", wraps=self.service._state_store.save) as save:
            for expanded in (False, True, False, True):
                started = time.perf_counter()
                self.tree._items["g"].setExpanded(expanded)
                self.app.processEvents()
                timings.append(time.perf_counter() - started)
                self.assertEqual(self.tree._items, rows)
            self.assertEqual(save.call_count, 4)
            fill.assert_not_called()
        changed.assert_not_called()
        print(f"group: 1006 signals, maximum toggle {max(timings) * 1000:.1f} ms, "
              f"persistence {max(persistence) * 1000:.1f} ms, no leaf rebuild")


if __name__ == "__main__":
    unittest.main()
