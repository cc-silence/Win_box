"""原生选择器策略与运行中只读浏览的定向回归，不启动文件浏览器。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
import ast
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from .dictionary_settings_page import DictionarySettingsPage


class Service(QObject):
    snapshotChanged = Signal(object)

    def __init__(self):
        super().__init__()
        self.snapshot = SimpleNamespace(task_state="idle")
        from modules.crack_services.dictionary_availability import DictionaryAvailability
        self.dictionary_availability = DictionaryAvailability(self)


class DictionaryReadonlyNativeTests(unittest.TestCase):
    """使用真实 Qt 输入事件；仅文件选择器与模态菜单替换为可控返回值。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Service()
        self.page = DictionarySettingsPage(self.service, {})
        self.page.resize(900, 750)
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page.dispose()
        self.page.close()
        self.page.deleteLater()
        self.service.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def busy(self, state="running"):
        self.service.snapshot = SimpleNamespace(task_state=state)
        self.service.snapshotChanged.emit(self.service.snapshot)
        self.app.processEvents()

    def test_native_multiselect_folder_cancel_and_last_directory(self):
        page = self.page
        page._dictionary_dir = "C:/wordlists"
        files = ["C:/wordlists/one.txt", "C:/wordlists/two.lst"]
        with patch.object(QFileDialog, "getOpenFileNames", return_value=(files, "")) as picker, \
                patch.object(QFileDialog, "getExistingDirectory", return_value="C:/wordlists/sub") as folders, \
                patch.object(page, "_append_dictionaries") as append, \
                patch("modules.main_pages.packet_capture.crack.dictionary_import_dialog.apply_common_dialog_theme") as theme:
            page._add_dictionaries()
            append.assert_called_once_with(files)
            args, kwargs = picker.call_args
            self.assertIs(args[0], page.window())
            self.assertEqual(args[2], page._dictionary_start_dir())
            for pattern in ("*.txt", "*.lst", "*.dic", "*.wordlist"):
                self.assertIn(pattern, args[3])
            for pattern in ("*.zip", "*.7z", "*.gz"):
                self.assertNotIn(pattern, args[3])
            self.assertEqual(len(args), 4)
            self.assertFalse(kwargs.get("options", QFileDialog.Options()) & QFileDialog.DontUseNativeDialog)
            page._add_dictionary_folder()
            append.assert_called_with(["C:/wordlists/sub"])
            self.assertEqual(len(folders.call_args.args), 3)
            self.assertFalse(folders.call_args.kwargs.get("options", QFileDialog.ShowDirsOnly) & QFileDialog.DontUseNativeDialog)
            picker.return_value = ([], "")
            folders.return_value = ""
            append.reset_mock()
            page._add_dictionaries()
            page._add_dictionary_folder()
            append.assert_not_called()
            theme.assert_not_called()
        self.assertFalse(self.app.testAttribute(Qt.AA_DontUseNativeDialogs))

    def test_picker_rechecks_busy_after_modal_return(self):
        def choose(*_args):
            self.busy()
            return ["C:/wordlists/one.txt"], ""
        with patch.object(QFileDialog, "getOpenFileNames", side_effect=choose) as picker, \
                patch.object(self.page, "_append_dictionaries") as append:
            self.page._add_dictionaries()
            append.assert_not_called()
            self.page._add_dictionaries()
            self.assertEqual(picker.call_count, 1)

    def test_archive_drop_shows_error_and_never_adds_or_extracts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dictionary.zip"
            path.write_bytes(b"not opened as archive")
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(path))])
            view = self.page.dict_list
            with patch("modules.main_pages.packet_capture.crack.dictionary_settings_page.MessageDialog") as message, \
                    patch("modules.crack_services.dictionary_sources._extract", side_effect=AssertionError) as extract:
                enter = QDragEnterEvent(QPoint(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                self.app.sendEvent(view.viewport(), enter)
                drop = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                self.app.sendEvent(view.viewport(), drop)
                deadline = time.monotonic() + 3
                while self.page._import_worker is not None and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.001)
                self.assertIsNone(self.page._import_worker)
                self.assertEqual(view.topLevelItemCount(), 0)
                message.assert_called_once()
                self.assertIn("不再支持压缩字典", message.call_args.args[1])
                extract.assert_not_called()

    def test_product_entry_points_keep_native_dialog_policy(self):
        """静态检查真实启动链，避免运行入口迁移用户配置或创建托盘。"""
        root = Path(__file__).resolve().parents[4]
        for relative in ("main.py", "modules/desktop_shell/application_bootstrap.py",
                         "modules/settings_window.py"):
            tree = ast.parse((root / relative).read_text(encoding="utf-8-sig"))
            attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            self.assertNotIn("AA_DontUseNativeDialogs", attributes, relative)
            self.assertNotIn("DontUseNativeDialog", attributes, relative)

    def test_busy_scroll_selection_and_all_mutation_gates(self):
        page, view = self.page, self.page.dict_list
        page.add_preset("second")
        for index in range(80):
            view.add_source(f"C:/wordlists/{index}.txt", metadata={"folder": False, "size": 100 + index})
        before = page.collect_settings()
        changes = Mock()
        page.settingsChanged.connect(changes)
        for state in ("starting", "running", "paused", "stopping"):
            self.busy(state)
            self.assertTrue(view.isEnabled())
            scroll = view.verticalScrollBar()
            self.assertTrue(scroll.isEnabled())
            self.assertGreater(scroll.maximum(), 0)
            scroll.setValue(0)
            point = view.viewport().rect().center()
            wheel = QWheelEvent(QPointF(point), QPointF(view.viewport().mapToGlobal(point)),
                                QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                                Qt.NoScrollPhase, False)
            self.app.sendEvent(view.viewport(), wheel)
            self.assertGreater(scroll.value(), 0)
            scroll.setValue(0)
            item = view.topLevelItem(0)
            rect = view.visualItemRect(item)
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(150, rect.center().y()))
            self.assertTrue(item.isSelected())
            QTest.keyClick(view, Qt.Key_Down)
            self.assertIs(view.currentItem(), view.topLevelItem(1))
            QTest.keyClick(view, Qt.Key_Up)
            self.assertIs(view.currentItem(), item)
            index = view.indexFromItem(item)
            self.assertFalse(page.checkbox_paint._allowed(index))
            self.assertFalse(item.flags() & Qt.ItemIsUserCheckable)
            check = page.checkbox_paint.indicator_rect(index).center()
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, check)
            QTest.keyClick(view, Qt.Key_Space)
            QTest.keyClick(view, Qt.Key_Delete)
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile("C:/wordlists/new.txt")])
            for event, handler in (
                (QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier), view.dragEnterEvent),
                (QDragMoveEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier), view.dragMoveEvent),
                (QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier), view.dropEvent),
            ):
                handler(event)
                self.assertFalse(event.isAccepted())
            internal = Mock()
            internal.source.return_value = view
            view.dropEvent(internal)
            internal.ignore.assert_called_once()
            with patch("modules.dialog_theme.create_themed_menu") as menu:
                page._open_dict_menu(rect.center())
                menu.assert_not_called()
            self.assertFalse(page._append_dictionaries(["C:/wordlists/new.txt"]))
            page._remove_dictionaries()
            page._move_dictionary(item, 79)
            page.preset_tabs.bar.setCurrentIndex(0)
            self.assertEqual(page._editing_id, before["editing_dictionary_preset"])
            self.assertIsNone(page.add_preset("blocked"))
            self.assertFalse(page.rename_preset(page._editing_id, "blocked"))
            self.assertEqual(page.collect_settings(), before)
            changes.assert_not_called()
        self.busy("idle")
        self.assertTrue(item.flags() & Qt.ItemIsUserCheckable)
        self.assertTrue(view.dragEnabled())
        QTest.keyClick(view, Qt.Key_Delete)
        self.assertEqual(view.topLevelItemCount(), 79)

    def test_context_menu_rechecks_permission_after_modal(self):
        view = self.page.dict_list
        view.add_source("C:/wordlists/one.txt", metadata={"folder": False, "size": 100})
        item = view.topLevelItem(0)
        item.setSelected(True)
        before = self.page.collect_settings()
        menu = Mock()
        actions = []
        def action(_label):
            result = object()
            actions.append(result)
            return result
        menu.addAction.side_effect = action
        def execute(_position):
            self.busy()
            return actions[1]
        menu.exec.side_effect = execute
        with patch("modules.dialog_theme.create_themed_menu", return_value=menu):
            self.page._open_dict_menu(view.visualItemRect(item).center())
        self.assertEqual(self.page.collect_settings(), before)


if __name__ == "__main__":
    unittest.main()
