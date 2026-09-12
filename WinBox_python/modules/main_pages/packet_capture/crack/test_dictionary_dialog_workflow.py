"""字典真实模态输入、紧凑布局与拖动高度回归。"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QStyleOptionButton

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .dictionary_settings_page import DictionarySettingsPage
from .dictionary_preset_widgets import PresetNameDialog
from ..capture_page_styles import CapturePageStyleManager


class Service(QObject):
    snapshotChanged = Signal(object)
    snapshot = SimpleNamespace(task_state="idle")

    def __init__(self):
        super().__init__()
        from modules.crack_services.dictionary_availability import DictionaryAvailability
        self.dictionary_availability = DictionaryAvailability(self)


class DictionaryDialogWorkflowTests(unittest.TestCase):
    """只构造字典页面，模态测试有独立取消期限，不替换 exec。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Service()
        self.form = DictionarySettingsPage(self.service, {})
        self.form.resize(900, 750)
        self.form.show()
        self.app.processEvents()

    def tearDown(self):
        self.form.dispose()
        self.form.close()
        self.form.deleteLater()
        self.service.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def input_dialog(self, launch, name, *, enter=True, initial=""):
        errors, results = [], []
        safety = QTimer()
        safety.setSingleShot(True)
        def cancel_stalled():
            errors.append(AssertionError("modal workflow timed out"))
            dialog = self.app.activeModalWidget()
            if dialog is not None:
                dialog.reject()
        safety.timeout.connect(cancel_stalled)
        def type_name():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, PresetNameDialog)
                dialog.finished.connect(results.append)
                self.assertIs(dialog.focusWidget(), dialog.edit)
                self.assertEqual(dialog.edit.selectedText(), initial)
                buttons = [dialog.findChild(QPushButton, key) for key in
                           ("settingsPrimaryButton", "settingsSecondaryButton")]
                self.assertGreaterEqual(buttons[1].x() - buttons[0].geometry().right() - 1, 8)
                QTest.keyClicks(dialog.edit, "ASCII 123 ")
                event = QInputMethodEvent()
                event.setCommitString(name)
                self.app.sendEvent(dialog.edit, event)
                if enter:
                    QTest.keyClick(dialog.edit, Qt.Key_Return)
                else:
                    button = dialog.findChild(QPushButton, "settingsPrimaryButton")
                    QTest.mouseClick(button, Qt.LeftButton)
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()
        safety.start(2000)
        QTimer.singleShot(0, type_name)
        try:
            launch()
        finally:
            safety.stop()
        if errors:
            raise errors[0]
        self.assertEqual(results, [1])

    def test_real_enter_click_rename_and_persist(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = CaptureSettingsManager(Path(directory) / "settings.json")
            saves = []
            def save():
                data = self.form.collect_settings()
                manager.save({"crack": data})
                saves.append(data)
            self.form.settingsChanged.connect(save)
            for enter in (True, False):
                count = self.form.preset_tabs.bar.count()
                self.input_dialog(self.form.preset_tabs.plus.click, "中文 456", enter=enter)
                self.assertEqual(self.form.preset_tabs.bar.count(), count + 1)
                identity = self.form._editing_id
                self.assertNotEqual(identity, "default")
                self.assertEqual(saves[-1]["editing_dictionary_preset"], identity)
                self.assertEqual(saves[-1]["dictionary_presets"][-1]["name"], "ASCII 123 中文 456")
                self.form.load_settings(manager.load()["crack"])
                self.assertEqual(self.form._editing_id, identity)
            self.input_dialog(lambda: self.form._rename_preset(2), "改名", initial="ASCII 123 中文 456")
            self.assertEqual(self.form._presets[2]["name"], "ASCII 123 改名")

    def test_real_creation_through_main_save_callback_selects_new_id(self):
        from modules.crack_services.crack_service import CrackService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from .crack_page import CrackPage
        with tempfile.TemporaryDirectory() as directory:
            manager = CaptureSettingsManager(Path(directory) / "settings.json")
            service = CrackService()
            settings = manager.load()
            page = CrackPage(service, settings["crack"])
            host = SimpleNamespace(settings=settings, crack_tab=page, crack_service=service,
                                   _save_settings_with_feedback=lambda: manager.save(settings))
            page.settingsChanged.connect(lambda: PacketCapturePage._save_crack_settings(host))
            try:
                page.resize(900, 750)
                page.tabs.setCurrentWidget(page.dictionary_page)
                page.show()
                self.app.processEvents()
                self.input_dialog(page.dictionary_page.preset_tabs.plus.click, "新预设")
                identity = page.dictionary_page._editing_id
                data = manager.load()["crack"]
                self.assertEqual(data["editing_dictionary_preset"], identity)
                self.assertEqual(data["selected_dictionary_presets"], ["default", identity])
                self.assertEqual(data["dictionary_presets"][-1]["name"], "ASCII 123 新预设")
                self.assertEqual(page.work_page.tools.preset_combo.itemData(2), identity)
                self.assertEqual(page.dictionary_page.preset_tabs.bar.currentIndex(), 1)
            finally:
                page.dispose()
                page.close()
                page.deleteLater()
                service.shutdown()
                service.deleteLater()

    def test_empty_enter_and_cancel_do_not_create(self):
        before = self.form.collect_settings()
        errors = []
        def cancel():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, PresetNameDialog)
                QTest.keyClicks(dialog.edit, "   ")
                self.assertFalse(dialog.findChild(QPushButton, "settingsPrimaryButton").isEnabled())
                QTest.keyClick(dialog.edit, Qt.Key_Return)
                QTest.mouseClick(dialog.findChild(QPushButton, "settingsSecondaryButton"), Qt.LeftButton)
            except BaseException as exc:
                errors.append(exc)
            finally:
                if dialog is not None:
                    dialog.reject()
        QTimer.singleShot(0, cancel)
        self.form.preset_tabs.plus.click()
        if errors:
            raise errors[0]
        self.assertEqual(self.form.collect_settings(), before)

    def test_themes_compact_plus_overflow_and_mouse_height(self):
        styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        form = self.form
        for light in (False, True):
            form.setStyleSheet(styles._capture_stylesheet(light))
            self.app.processEvents()
            tabs, handle = form.preset_tabs, form.dictionary_resize_handle
            self.assertLessEqual(form.dictionary_panel.y() - (tabs.y() + tabs.height()), 8)
            self.assertLessEqual(tabs.height(), tabs.bar.height() + 8)
            self.assertTrue(handle.testAttribute(Qt.WA_StyledBackground))
            self.assertEqual(handle.cursor().shape(), Qt.SizeVerCursor)
            self.assertEqual(handle.y(), form.dict_list.geometry().bottom() + 1)
            self.assertLessEqual(form.dict_add_button.y() - form.dictionary_panel.geometry().bottom() - 1, 6)
            self.assertEqual(tabs.plus.text(), "")
            self.assertFalse(tabs.plus.icon().isNull())
            self.assertEqual(tabs.plus.width(), tabs.plus.height())
            self.assertGreaterEqual(tabs.plus.width(), 28)
            self.assertFalse(form.grab().isNull())
        changes = []
        form.settingsChanged.connect(lambda: changes.append(form.collect_settings()))
        handle = form.dictionary_resize_handle
        start = handle.rect().center()
        QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, start)
        QTest.mouseMove(handle, start + QPoint(0, 90))
        QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, start)
        self.app.processEvents()
        self.assertEqual(form.dict_list.height(), 330)
        self.assertEqual(changes[-1]["dictionary_table_height"], 330)
        saved = form.collect_settings()
        with tempfile.TemporaryDirectory() as directory:
            manager = CaptureSettingsManager(Path(directory) / "height.json")
            manager.save({"crack": saved})
            saved = manager.load()["crack"]
        form.hide()
        self.app.processEvents()
        self.assertEqual(form.collect_settings()["dictionary_table_height"], 330)
        form.load_settings(saved)
        form.show()
        for index in range(12):
            form.add_preset(f"long preset {index}")
        self.app.processEvents()
        tabs = form.preset_tabs
        self.assertLessEqual(abs(tabs.plus.x() - tabs.bar.geometry().right() - 1), 4)
        self.assertGreater(tabs.horizontalScrollBar().maximum(), 0)
        self.assertTrue(tabs.viewport().rect().contains(tabs.plus.mapTo(tabs.viewport(), tabs.plus.rect().center())))
        tabs.bar.setCurrentIndex(0)
        self.app.processEvents()
        self.assertEqual(tabs.horizontalScrollBar().value(), 0)
        for width in (480, 1100):
            form.resize(width, 750)
            tabs.bar.setCurrentIndex(tabs.bar.count() - 1)
            self.app.processEvents()
            self.assertTrue(tabs.viewport().rect().contains(tabs.plus.mapTo(tabs.viewport(), tabs.plus.rect().center())))
        self.assertEqual(form.dict_list.height(), 330)
