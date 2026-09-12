"""四个实际表格的拖涂、事务、主题及原生边缘滚动测试。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractItemView
from modules.common_widgets.test_checkbox_paint import move, wait
from modules.crack_services.models import CrackTarget, CrackSnapshot, TargetGroup
from modules.capture_services.openwrt.models import AccessPointInfo
from modules.main_pages.packet_capture.capture_page_styles import CapturePageStyleManager
from .crack_target_table import CrackTargetTable
from .dictionary_settings_page import DictionarySettingsPage
from .dictionary_import_dialog import DictionaryDuplicateDialog
from ..openwrt.access_point_table import AccessPointTable


class Service(QObject):
    snapshotChanged = Signal(object)

    def __init__(self):
        super().__init__()
        self.snapshot = CrackSnapshot()
        from modules.crack_services.dictionary_availability import DictionaryAvailability
        self.dictionary_availability = DictionaryAvailability(self)


class TablePaintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widgets = []
        self.service = Service()

    def tearDown(self):
        for widget in reversed(self.widgets):
            if isinstance(widget, DictionarySettingsPage):
                widget.dispose()
            widget.close()
            widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def show(self, widget):
        self.widgets.append(widget)
        widget.resize(1100, 480)
        widget.show()
        self.app.processEvents()
        return widget

    def point(self, view, item, column):
        index = (view.indexFromItem(item, column) if hasattr(view, "topLevelItem")
                 else view.indexFromItem(item))
        return view._checkbox_paint.indicator_rect(index).center()

    def test_four_tables_both_themes_stationary_edge(self):
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            target = CrackTargetTable()
            target.set_targets([CrackTarget(target_id=str(i), ssid=f"name {i}") for i in range(100)])
            ap = AccessPointTable()
            ap.set_access_points([AccessPointInfo(bssid=f"02:00:00:00:00:{i:02x}", encryption="WPA2") for i in range(100)])
            form = DictionarySettingsPage(self.service, {})
            for i in range(100):
                form.dict_list.add_source(f"C:/fixture/{i}.txt", False, metadata={"folder": False, "size": i})
            dialog = DictionaryDuplicateDialog([
                {"path": f"C:/fixture/{i}.txt", "size": i, "matches": ("C:/fixture/prior.txt",)}
                for i in range(100)], lambda: True)
            for owner, view, column, items in (
                (target, target, 1, [target._items[str(i)] for i in range(100)]),
                (ap, ap, 1, [ap.item(i, 1) for i in range(100)]),
                (form, form.dict_list, 0, [form.dict_list.topLevelItem(i) for i in range(100)]),
                (dialog, dialog.table, 0, [dialog.table.topLevelItem(i) for i in range(100)])):
                with self.subTest(light=light, view=type(owner).__name__):
                    owner.setStyleSheet(styles._capture_stylesheet(light))
                    self.show(owner)
                    first = self.point(view, items[0], column)
                    self.assertTrue(view.viewport().rect().contains(first))
                    QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
                    index = view.indexAt(first)
                    self.assertEqual(Qt.CheckState(index.data(Qt.CheckStateRole)), Qt.Checked)
                    edge = QPoint(first.x(), view.viewport().height() - 2)
                    move(view, edge)
                    before = view.verticalScrollBar().value()
                    wait(750)
                    self.assertGreater(view.verticalScrollBar().value(), before)
                    last = view.indexAt(edge)
                    self.assertEqual(Qt.CheckState(last.data(Qt.CheckStateRole)), Qt.Checked)
                    self.assertEqual(view.selectedItems(), [])
                    QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, edge)
                    self.assertFalse(view._checkbox_paint.active)
                    owner.hide()

    def test_group_dedupe_immediate_tristate_one_commit_and_rollback(self):
        calls = []
        view = self.show(CrackTargetTable(commit_checks=lambda changes: calls.append(dict(changes)) or False))
        targets = [CrackTarget(target_id=str(i), group_id="group", selected=i == 0) for i in range(8)]
        groups = (TargetGroup("group", "Folder"),)
        view.set_targets(targets, groups=groups)
        group = view.topLevelItem(0)
        self.assertEqual(group.checkState(0), Qt.PartiallyChecked)
        first = self.point(view, group, 0)
        last = self.point(view, view._items["6"], 1)
        QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        self.assertEqual(group.checkState(0), Qt.Checked)
        move(view, last)
        move(view, first)
        view.set_targets(list(reversed(targets)), groups=groups)
        self.assertIs(view._items["0"], group.child(0))
        self.assertEqual(calls, [])
        QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        self.assertEqual(calls, [{str(i): True for i in range(1, 8)}])
        self.assertEqual(view._items["1"].checkState(1), Qt.Unchecked)
        self.assertEqual(view.topLevelItem(0).checkState(0), Qt.PartiallyChecked)

    def test_busy_midgesture_and_guarded_dialog_press(self):
        view = self.show(CrackTargetTable())
        targets = [CrackTarget(target_id=str(i)) for i in range(5)]
        view.set_targets(targets)
        first = self.point(view, view._items["0"], 1)
        QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        view.set_targets(targets, busy=True)
        self.assertFalse(view.checkbox_paint.active)
        self.assertEqual(view._items["0"].checkState(1), Qt.Unchecked)
        dialog = self.show(DictionaryDuplicateDialog([
            {"path": "C:/fixture/a.txt", "size": 10, "matches": ()}], lambda: False))
        item = dialog.table.topLevelItem(0)
        QTest.mouseClick(dialog.table.viewport(), Qt.LeftButton, Qt.NoModifier, self.point(dialog.table, item, 0))
        self.assertEqual(item.checkState(0), Qt.Unchecked)

    def test_ap_refresh_freeze_and_open_network_guard(self):
        view = self.show(AccessPointTable())
        points = [AccessPointInfo(bssid=str(i), encryption="OPN" if i == 1 else "WPA2", ssid="test") for i in range(8)]
        view.set_access_points(points)
        view.sortByColumn(1, Qt.AscendingOrder)
        changes = []
        view.selectionChangedByUser.connect(changes.append)
        items = [view.item(i, 1) for i in range(8)]
        first, last = self.point(view, items[0], 1), self.point(view, items[6], 1)
        QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        move(view, last)
        view.set_access_points([replace(p, power=-30) for p in points])
        self.assertFalse(view.isSortingEnabled())
        self.assertEqual(view.item(0, 1), items[0])
        self.assertEqual(items[0].checkState(), Qt.Checked)
        self.assertEqual(items[1].checkState(), Qt.Unchecked)
        self.assertEqual(changes, [])
        QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, last)
        self.assertTrue(view.isSortingEnabled())
        self.assertEqual(len(changes), 1)

    def test_dictionary_plain_selection_and_internal_move(self):
        form = self.show(DictionarySettingsPage(self.service, {}))
        view = form.dict_list
        for i in range(5):
            view.add_source(f"C:/fixture/{i}.txt", False, metadata={"folder": False, "size": 10})
        self.app.processEvents()
        items = [view.topLevelItem(i) for i in range(5)]
        first = view.visualItemRect(items[0]).center()
        second = view.visualItemRect(items[1]).center()
        QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, first)
        QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.ControlModifier, second)
        self.assertEqual(len(view.selectedItems()), 2)
        self.assertFalse(view._checkbox_paint.active)
        destination = QPointF(view.visualItemRect(items[4]).bottomRight())
        accepted = []
        # Qt's modal OS drag loop cannot run offscreen; invoke its existing drop endpoint.
        view.dropEvent(SimpleNamespace(source=lambda: view, position=lambda: destination,
            setDropAction=lambda action: None, accept=lambda: accepted.append(True)))
        self.assertEqual([view.topLevelItem(i) for i in range(5)], items[2:] + items[:2])
        self.assertEqual(accepted, [True])
        self.assertTrue(all(item.checkState(0) == Qt.Unchecked for item in items))

    def test_work_page_single_service_transaction_and_failed_store(self):
        from modules.crack_services.crack_service import CrackService
        from .crack_work_page import CrackWorkPage
        service = CrackService()
        service.snapshot = replace(service.snapshot, targets=tuple(
            CrackTarget(target_id=str(i), hash_file=f"fixture-{i}") for i in range(6)))
        work = self.show(CrackWorkPage(service))
        table = work.targets
        for success in (True, False):
            with patch.object(service, "_persist_targets", return_value=success) as persist:
                before = service.snapshot.targets
                first = self.point(table, table._items["0"], 1)
                last = self.point(table, table._items["5"], 1)
                QTest.mousePress(table.viewport(), Qt.LeftButton, Qt.NoModifier, first)
                move(table, last)
                self.assertEqual(persist.call_count, 0)
                self.assertEqual(service.snapshot.targets, before)
                QTest.mouseRelease(table.viewport(), Qt.LeftButton, Qt.NoModifier, last)
                self.assertEqual(persist.call_count, 1)
                self.assertTrue(all(t.selected for t in service.snapshot.targets))
                self.assertTrue(all(table._items[str(i)].checkState(1) == Qt.Checked for i in range(6)))
        service.snapshotChanged.disconnect(work.apply_snapshot)
        service.deleteLater()

    def test_external_url_drop_remains_native_dispatch(self):
        form = self.show(DictionarySettingsPage(self.service, {}))
        target = self.show(CrackTargetTable())
        for view in (form.dict_list, target):
            received = []
            if view is target:
                view.filesDropped.connect(received.append)
            else:
                view._add_paths = lambda paths: received.append(paths) or True
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile("C:/fixture/a.cap")])
            enter = QDragEnterEvent(QPoint(40, 40), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(view.viewport(), enter)
            self.assertTrue(enter.isAccepted())
            drop = QDropEvent(QPointF(40, 40), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(view.viewport(), drop)
            self.assertTrue(drop.isAccepted())
            self.assertEqual(len(received), 1)
            self.assertFalse(view._checkbox_paint.active)


if __name__ == "__main__":
    unittest.main()
