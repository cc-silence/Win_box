"""字典预设标签、弹窗和导入所属预设的离屏回归。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtCore import QEvent, QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QMenu
from PySide6.QtTest import QTest
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .test_checkbox_paint_tables import Service
from .dictionary_settings_page import DictionarySettingsPage
from .dictionary_import_dialog import DictionaryDuplicateDialog, DictionaryDuplicateReportDialog
from .dictionary_preset_widgets import PresetNameDialog
from .crack_tool_panel import CrackToolPanel
from ..capture_page_styles import CapturePageStyleManager


class PresetUiTests(unittest.TestCase):
    """不启动外部进程，真实控件与后台元数据准备。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.service = Service()
        self.form = DictionarySettingsPage(self.service, {})
        self.form.resize(900, 650)
        self.form.show()
        self.app.processEvents()

    def tearDown(self):
        self.form.dispose()
        self.form.close()
        self.form.deleteLater()
        self.service.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def wait_import(self):
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        self.form.importFinished.connect(loop.quit)
        timer.start(5000)
        if self.form._cancel is not None:
            loop.exec()
        timer.stop()
        self.form.importFinished.disconnect(loop.quit)
        self.assertIsNone(self.form._cancel)

    def test_add_rename_independent_lists_save_and_plus_geometry(self):
        form = self.form
        form.dict_list.add_source(str(self.root / "first.txt"), False, excluded_paths=[str(self.root / "skip.txt")])
        def name(dialog):
            dialog.edit.setText("第二预设")
            dialog.accept()
            return dialog.result()
        with patch.object(PresetNameDialog, "exec", name):
            form.preset_tabs.plus.click()
        identity = form._editing_id
        self.assertNotEqual(identity, "default")
        self.assertEqual(form.dict_list.topLevelItemCount(), 0)
        form.dict_list.add_source(str(self.root / "second.txt"), True)
        self.assertTrue(form.rename_preset(identity, "重命名"))
        form.preset_tabs.bar.setCurrentIndex(0)
        self.assertEqual(form.dict_list.topLevelItemCount(), 1)
        self.assertEqual(form.dict_list.topLevelItem(0).checkState(0), Qt.Unchecked)
        manager = CaptureSettingsManager(self.root / "settings.json")
        manager.save({"crack": form.collect_settings()})
        form.load_settings(manager.load()["crack"])
        self.assertEqual(form._presets[1]["id"], identity)
        self.assertEqual(form._presets[1]["name"], "重命名")
        self.assertEqual(len(form._presets[0]["dictionaries"][0]["excluded_paths"]), 1)
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        for light in (False, True):
            form.setStyleSheet(styles._capture_stylesheet(light))
            for width in (480, 1100):
                form.resize(width, 650)
                self.app.processEvents()
                tabs = form.preset_tabs
                last = tabs.bar.tabRect(tabs.bar.count() - 1)
                self.assertLessEqual(abs(tabs.plus.x() - (tabs.bar.x() + last.right() + 1)), 4)
                self.assertFalse(form.grab().isNull())
        for i in range(12):
            form.add_preset(f"long preset {i}")
        self.app.processEvents()
        tabs = form.preset_tabs
        self.assertLessEqual(abs(tabs.plus.x() - (tabs.bar.x() + tabs.bar.tabRect(tabs.bar.count() - 1).right() + 1)), 4)

    def test_popup_multi_none_all_and_new_default_selection(self):
        tools = CrackToolPanel({})
        tools.sync_presets([{"id": "default", "name": "默认"}, {"id": "two", "name": "第二"}])
        try:
            tools.show()
            self.app.processEvents()
            combo = tools.preset_combo
            changes, identities = [], []
            tools.settingsChanged.connect(lambda: changes.append(True))
            combo.selectionChanged.connect(identities.append)
            combo.showPopup()
            self.app.processEvents()
            for row, expected in ((0, []), (2, ["two"]), (0, ["default", "two"])):
                point = combo.view().visualRect(combo.model().index(row, 0)).center()
                QTest.mouseClick(combo.view().viewport(), Qt.LeftButton, Qt.NoModifier, point)
                self.assertTrue(combo.view().isVisible())
                self.assertEqual(tools.collect_settings()["selected_dictionary_presets"], expected)
                self.assertEqual(identities[-1], tuple(expected))
            self.assertEqual(len(changes), 3)
            combo.hidePopup()
            tools._selected_presets.clear()
            tools.sync_presets([{"id": "default", "name": "改名"}, {"id": "two", "name": "第二"}, {"id": "new", "name": "新增"}])
            self.assertEqual(tools.collect_settings()["selected_dictionary_presets"], ["new"])
        finally:
            tools.deleteLater()

    def test_context_menu_targets_inactive_and_ignores_blank(self):
        """真实右键上下文事件及菜单点击不切换正在编辑的标签。"""
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtCore import QPoint
        form = self.form
        other = form.add_preset("other")
        bar = form.preset_tabs.bar
        self.app.processEvents()
        def choose():
            menu = self.app.activePopupWidget()
            if isinstance(menu, QMenu):
                QTest.mouseClick(menu, Qt.LeftButton, Qt.NoModifier,
                                 menu.actionGeometry(menu.actions()[1]).center())
        point = bar.tabRect(0).center()
        QTest.mouseClick(bar, Qt.RightButton, Qt.NoModifier, point)
        QTimer.singleShot(0, choose)
        event = QContextMenuEvent(QContextMenuEvent.Mouse, point, bar.mapToGlobal(point))
        self.app.sendEvent(bar, event)
        self.assertEqual(form._editing_id, other)
        self.assertEqual([p["id"] for p in form._presets], [other])
        form.dict_list.add_source(str(self.root / "retained.txt"), False)
        sources = form.collect_settings()["dictionary_presets"][0]["dictionaries"]
        self.assertTrue(form.delete_preset(other))
        self.assertEqual(form._editing_id, "default")
        self.assertEqual(form._presets[0]["dictionaries"], sources)
        with patch("modules.dialog_theme.create_themed_menu") as menu:
            form.preset_tabs._open_menu(QPoint(-5, -5))
            menu.assert_not_called()

    def test_delete_neighbors_last_pending_sources_and_disk(self):
        form = self.form
        files = [self.root / f"{i}.txt" for i in range(3)]
        for path in files:
            path.write_bytes(b"unchanged\r\n")
        form.dict_list.add_source(str(files[0]), False, excluded_paths=[str(files[1])])
        second = form.add_preset("second")
        form.dict_list.add_source(str(files[1]), True)
        third = form.add_preset("third")
        form.dict_list.add_source(str(files[2]), False)
        form.mask_edit.setText("?d?d")
        bar = form.preset_tabs.bar
        bar.setCurrentIndex(1)
        changes = []
        form.settingsChanged.connect(lambda: changes.append(form.collect_settings()))
        self.assertTrue(form.delete_preset(second))
        self.assertEqual(form._editing_id, third)
        self.assertEqual(bar.currentIndex(), 1)
        self.assertEqual(len(changes), 1)
        self.assertTrue(form.delete_preset(third))
        self.assertEqual(form._editing_id, "default")
        before = form.collect_settings()
        form.rename_preset("default", "custom")
        self.assertTrue(form.delete_preset("default"))
        self.assertEqual(form._presets[0]["name"], "默认")
        self.assertEqual(form.collect_settings(), before)
        self.assertFalse(form.delete_preset("missing"))
        for path in files:
            self.assertEqual(path.read_bytes(), b"unchanged\r\n")

    def test_rename_dialog_cancel_invalid_duplicates_and_busy(self):
        form = self.form
        other = form.add_preset("Same")
        form.dict_list.add_source(str(self.root / "pending.txt"), False)
        before = form.collect_settings()
        for text, accepted in (("cancelled", False), ("   ", True)):
            def edit(dialog):
                dialog.edit.setText(text)
                return dialog.Accepted if accepted else dialog.Rejected
            with patch.object(PresetNameDialog, "exec", edit):
                form._rename_preset(0)
            self.assertEqual(form.collect_settings(), before)
        for name in (" Same ", "same"):
            def edit(dialog):
                dialog.edit.setText(name)
                return dialog.Accepted
            with patch.object(PresetNameDialog, "exec", edit):
                form._rename_preset(0)
            self.assertEqual(form.preset_tabs.bar.tabText(0), name.strip())
            self.assertEqual(form._editing_id, other)
            self.assertEqual(form.collect_settings()["dictionary_presets"][1], before["dictionary_presets"][1])
        for state in ("starting", "running", "paused", "stopping"):
            form.service.snapshot = replace(form.service.snapshot, task_state=state)
            form._apply_busy_state(form.service.snapshot)
            saved = form.collect_settings()
            self.assertFalse(form.delete_preset(other))
            self.assertFalse(form.rename_preset(other, "blocked"))
            with patch("modules.dialog_theme.create_themed_menu") as menu:
                form.preset_tabs._open_menu(form.preset_tabs.bar.tabRect(0).center())
                menu.assert_not_called()
            self.assertEqual(form.collect_settings(), saved)
        form.service.snapshot = replace(form.service.snapshot, task_state="idle")
        form._cancel = Event()
        self.assertFalse(form.delete_preset(other))
        form._cancel = None


    def test_preset_plus_composed_style_limits_and_dynamic_geometry(self):
        """实际字典页合并基础主题后无越界，缩放和改字号仍保持紧凑加号。"""
        from PySide6.QtCore import qInstallMessageHandler
        from PySide6.QtWidgets import QTabWidget
        from modules.main_pages.base_page_styles import (
            dark_base_page_stylesheet, light_base_page_stylesheet,
        )
        from modules.ui_scale_manager import UiScaleManager

        messages = []
        previous = qInstallMessageHandler(lambda _kind, _context, text: messages.append(text))
        container = QTabWidget()
        container.setObjectName("crackCaptureTabs")
        container.addTab(self.form, "Dictionary")
        container.show()
        try:
            for light in (False, True):
                sides = []
                for scale, font_size in ((100, 10), (150, 10), (150, 18), (100, 10)):
                    manager = UiScaleManager(scale, font_size=font_size)
                    styles = CapturePageStyleManager(SimpleNamespace(scale_manager=manager))
                    base = (light_base_page_stylesheet("", manager) if light
                            else dark_base_page_stylesheet(manager))
                    container.setStyleSheet(base + styles._capture_stylesheet(light))
                    for width in (480, 960):
                        container.setFixedSize(width, 650)
                        for _ in range(4):
                            self.app.processEvents()
                        tabs = self.form.preset_tabs
                        side = max(28, tabs.bar.sizeHint().height())
                        with self.subTest(light=light, scale=scale, font=font_size, width=width):
                            self.assertEqual(tabs.plus.width(), side)
                            self.assertEqual(tabs.plus.height(), side)
                            self.assertLess(tabs.plus.width(), tabs.viewport().width())
                            self.assertLessEqual(tabs.plus.maximumWidth(), 16777215)
                            self.assertLessEqual(tabs.plus.maximumHeight(), 16777215)
                            self.assertFalse(tabs.grab().isNull())
                    sides.append(side)
                self.assertGreater(sides[1], sides[0])
                self.assertGreater(sides[2], sides[1])
                self.assertEqual(sides[3], sides[0])
            self.assertEqual([m for m in messages if "setMaximumSize" in m or "parse" in m.lower()], [])
        finally:
            self.form.setParent(None)
            container.close()
            container.deleteLater()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)
            qInstallMessageHandler(previous)

    def test_cross_preset_dialog_three_buttons_and_cancel_origin(self):
        path = self.root / "prior.txt"
        path.write_bytes(b"12345678")
        self.form.dict_list.add_source(str(path), True)
        identity = self.form.add_preset("新预设")
        original = self.form.collect_settings()
        for mode in ("cancel", "skip", "all", "selected"):
            self.form.load_settings(original)
            def review(dialog):
                self.assertEqual(dialog.table.columnCount(), 4)
                self.assertEqual(dialog.table.topLevelItem(0).text(3), str(path))
                self.assertFalse(self.form.preset_tabs.isEnabled())
                self.form.preset_tabs.bar.setCurrentIndex(0)
                self.assertEqual(self.form._editing_id, identity)
                self.assertFalse(self.form.rename_preset(identity, "wrong"))
                if mode == "cancel":
                    dialog.reject()
                else:
                    dialog.table.topLevelItem(0).setCheckState(0, Qt.Checked)
                    dialog.buttons[{"skip": 0, "all": 1, "selected": 2}[mode]].click()
                return dialog.result()
            with patch.object(DictionaryDuplicateDialog, "exec", review), \
                    patch.object(DictionaryDuplicateReportDialog, "exec", return_value=1):
                self.assertTrue(self.form._append_dictionaries([str(path)]))
                self.wait_import()
            data = self.form.collect_settings()
            self.assertEqual(data["dictionary_presets"][0], original["dictionary_presets"][0])
            self.assertEqual(len(data["dictionary_presets"][1]["dictionaries"]), int(mode in {"all", "selected"}))

    def test_combo_theme_geometry_rename_open_popup_and_reload(self):
        tools = CrackToolPanel({})
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        tools.setFixedWidth(186)
        tools.show()
        try:
            for light in (False, True):
                tools.setStyleSheet(styles._capture_stylesheet(light))
                tools.sync_presets([{"id": "default", "name": "Mixed 12 中文 !"}])
                self.app.processEvents()
                combo = tools.preset_combo
                self.assertEqual(combo.height(), tools.after_combo.height())
                self.assertEqual(combo.width(), tools.after_combo.width())
                combo.showPopup()
                self.app.processEvents()
                tools.sync_presets([{"id": "default", "name": "Renamed 中文"}])
                self.assertTrue(combo.view().isVisible())
                self.assertEqual(combo.itemText(1), "Renamed 中文")
                self.assertFalse(combo.grab().isNull())
                self.assertFalse(combo.view().grab().isNull())
                combo.hidePopup()
            data = dict(tools.collect_settings(), dictionary_presets=[
                {"id": "default", "name": "Renamed 中文", "dictionaries": []}])
            manager = CaptureSettingsManager(self.root / "combo.json")
            manager.save({"crack": data})
            tools.load_settings(manager.load()["crack"])
            self.assertEqual(tools.collect_settings()["selected_dictionary_presets"], ["default"])
            self.assertEqual(tools.preset_combo.itemText(1), "Renamed 中文")
        finally:
            tools.close()
            tools.deleteLater()

    def test_cancel_pending_scan_leaves_origin_unchanged(self):
        from modules.crack_services.dictionary_import import prepare_preset_import
        path = self.root / "file.txt"
        path.write_bytes(b"abc")
        identity = self.form.add_preset("第二")
        original = self.form.collect_settings()
        entered, gate = Event(), Event()
        def prepare(*args, **kwargs):
            entered.set()
            if not gate.wait(3):
                raise TimeoutError("test gate")
            return prepare_preset_import(*args, **kwargs)
        with patch("modules.crack_services.dictionary_import.prepare_preset_import", prepare):
            self.form._append_dictionaries([str(path)])
            self.assertTrue(entered.wait(1))
            self.form.preset_tabs.bar.setCurrentIndex(0)
            self.assertEqual(self.form._editing_id, identity)
            self.form.cancel_button.click()
            gate.set()
            self.wait_import()
        self.assertEqual(self.form.collect_settings(), original)

    def test_page_facade_persists_editing_and_run_selection_separately(self):
        from modules.crack_services.crack_service import CrackService
        from .crack_page import CrackPage
        manager = CaptureSettingsManager(self.root / "settings.json")
        service = CrackService()
        page = CrackPage(service, manager.load()["crack"])
        rebuilt = None
        try:
            first = page.dictionary_page.add_preset("第二")
            data = page.collect_settings()
            self.assertEqual(data["selected_dictionary_presets"], ["default", first])
            page.work_page.tools._selected_presets.clear()
            page.dictionary_page.preset_tabs.bar.setCurrentIndex(0)
            manager.save({"crack": page.collect_settings()})
            rebuilt = CrackPage(service, manager.load()["crack"])
            self.assertEqual(rebuilt.collect_settings()["selected_dictionary_presets"], [])
            self.assertEqual(rebuilt.collect_settings()["editing_dictionary_preset"], "default")
            new = rebuilt.dictionary_page.add_preset("新增")
            self.assertEqual(rebuilt.collect_settings()["selected_dictionary_presets"], [new])
            rebuilt.dictionary_page.rename_preset(first, "改名")
            self.assertEqual(rebuilt.collect_settings()["selected_dictionary_presets"], [new])
            from modules.main_pages.packet_capture_page import PacketCapturePage
            host = SimpleNamespace(settings={"crack": rebuilt.collect_settings()},
                crack_tab=rebuilt, crack_service=service,
                _save_settings_with_feedback=lambda: manager.save(host.settings))
            rebuilt.settingsChanged.connect(lambda: PacketCapturePage._save_crack_settings(host))
            rebuilt.dictionary_page.dict_list.add_source(str(self.root / "pending.txt"), False)
            rebuilt.dictionary_page.mask_edit.setText("?d?d")
            self.assertTrue(rebuilt.dictionary_page.delete_preset(first))
            loaded = manager.load()["crack"]
            self.assertEqual(loaded["selected_dictionary_presets"], [new])
            self.assertEqual(loaded["editing_dictionary_preset"], new)
            self.assertEqual(loaded["mask"], "?d?d")
            self.assertFalse(loaded["dictionary_presets"][-1]["dictionaries"][0]["enabled"])
            self.assertTrue(rebuilt.dictionary_page.delete_preset(new))
            loaded = manager.load()["crack"]
            self.assertEqual(loaded["selected_dictionary_presets"], [])
            self.assertEqual(loaded["editing_dictionary_preset"], "default")
            self.assertTrue(rebuilt.dictionary_page.delete_preset("default"))
            self.assertEqual(manager.load()["crack"]["selected_dictionary_presets"], [])
            rebuilt.dictionary_page.load_settings(manager.load()["crack"])
            self.assertEqual(rebuilt.dictionary_page._editing_id, "default")
        finally:
            for widget in (page, rebuilt):
                if widget is not None:
                    widget.dispose()
                    widget.deleteLater()
            service.shutdown()
            service.deleteLater()
