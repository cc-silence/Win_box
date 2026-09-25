"""独立主窗口和业务弹窗的真实几何、像素与主题回归，仅用临时数据。"""
import os
from pathlib import Path
from threading import Event
import unittest
from PySide6.QtCore import QEvent, QPoint, Qt, QObject, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QScrollArea
from test_independence import IndependenceTests
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.main_pages.packet_capture.crack.group_dialog import GroupNameDialog
from modules.main_pages.packet_capture.crack.result_dialog import CrackResultDialog
from modules.main_pages.packet_capture.crack.ssid_dialog import SsidConfirmDialog
from modules.main_pages.packet_capture.crack.export_dialog import ExportPackageDialog, ExportProgressDialog
from modules.main_pages.packet_capture.crack.dictionary_import_dialog import (
    DictionaryHashProgressDialog, DictionaryDuplicateDialog, DictionaryDuplicateReportDialog,
    DictionaryMoveProgressDialog,
)


class FakeExportJob(QObject):
    settled = Signal(object)
    kind = "preflight"


class VisualShellTests(IndependenceTests):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in ("msyh.ttc", "arial.ttf"):
            QFontDatabase.addApplicationFont(str(fonts / name))

    def settle(self):
        for _ in range(3):
            self.app.processEvents()

    def sample(self, widget, point):
        image = widget.grab().toImage()
        ratio = image.devicePixelRatio()
        return image.pixelColor(round(point.x() * ratio), round(point.y() * ratio)).name()

    def test_pages_geometry_and_surface_pixels(self):
        w = self.window
        tabs = w.page.crack_tab.tabs
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())],
                         ["跑包", "跑包记录", "字典设置", "常规设置", "字典去重"])
        self.assertFalse(hasattr(self.service, "handshake_conversion"))
        out = Path("build/ui-review")
        out.mkdir(parents=True, exist_ok=True)
        for light in (True, False):
            if w.light_theme != light:
                w.toggle_theme()
            for level in (100, 125, 150, 175):
                with self.subTest(light=light, scale=level):
                    print("LAYOUT", light, level, flush=True)
                    w.set_appearance(level, "default", "ask")
                    w.resize(min(1920, round(1280 * level / 100)), min(1080, round(720 * level / 100)))
                    tabs.setCurrentIndex(w.page.crack_tab.TAB_KEYS.index("settings"))
                    self.settle()
                    scale = w.scale_manager
                    self.assertEqual(w.title_bar.height(), scale.px(42))
                    bar = tabs.tabBar()
                    widths = [bar.tabRect(i).width() for i in range(tabs.count())]
                    self.assertLessEqual(max(widths) - min(widths), 1)
                    self.assertEqual(sum(widths), bar.width())
                    self.assertLess(bar.width(), tabs.width())
                    for button in (w.theme_button, w.minimize_button, w.maximize_button, w.close_btn):
                        self.assertFalse(button.icon().isNull())
                        self.assertEqual(button.width(), scale.px(32))
                        self.assertEqual(button.height(), scale.px(32))
                        self.assertTrue(w.rect().contains(button.mapTo(w, button.rect().bottomRight())))
                    from modules.desktop_shell.appearance_panel import AppearancePanel
                    appearance = w.findChild(AppearancePanel)
                    settings_layout = appearance.parentWidget().layout()
                    self.assertIs(settings_layout.itemAt(settings_layout.count() - 2).widget(), appearance)
                    self.assertIsNotNone(settings_layout.itemAt(settings_layout.count() - 1).spacerItem())
                    controls = (appearance.scale_combo, appearance.font_combo, appearance.close_combo)
                    self.assertEqual(len({c.mapTo(w, QPoint()).y() for c in controls}), 1)
                    for c in controls:
                        self.assertEqual(c.objectName(), "captureComboBox")
                        self.assertAlmostEqual(c.font().pointSizeF(), scale.font_pt(), delta=0.1)
                        self.assertGreaterEqual(c.height(), c.fontMetrics().height() + scale.px(4))
                    expected = "#e9eff6" if light else "#1d2126"
                    settings = w.page.crack_tab.settings_page
                    for checkbox in (settings.cpu_radio, settings.gpu_radio, settings.use_cuda):
                        self.assertEqual(self.sample(w, checkbox.mapTo(w, QPoint(checkbox.width() - 3, 2))), expected)
                    w.grab().save(str(out / ("settings-" + str(light) + "-" + str(level) + ".png")))
                    tabs.setCurrentIndex(w.page.crack_tab.TAB_KEYS.index("tools"))
                    self.settle()
                    tools = w.page.crack_tab.tools_page
                    self.assertTrue(tools._options_header_row.isHidden())
                    self.assertTrue(tools._options_title.isVisible())
                    gap = tools.mode_card.geometry().bottom() + max(1, scale.px(3))
                    actual = self.sample(w, tools.content.mapTo(w, QPoint(5, gap)))
                    self.assertEqual(actual, "#f3f6fb" if light else "#14171a")
                    horizontal = tools.scroll_area.horizontalScrollBar()
                    if tools.content.width() > tools.scroll_area.viewport().width():
                        self.assertGreater(horizontal.maximum(), 0)
                        horizontal.setValue(horizontal.maximum())
                        self.settle()
                        self.assertLessEqual(tools.content.geometry().right(),
                                             tools.scroll_area.viewport().width())
                        horizontal.setValue(0)
                    for mode in ("compare", "auto"):
                        tools.operation.setCurrentIndex(tools.operation.findData(mode))
                        self.settle()
                        views = (tools.inputs, tools.targets) if mode == "compare" else (tools.inputs,)
                        for view in views:
                            container = view.verticalScrollBar().parentWidget()
                            center = QPoint(view.width() // 2, view.height() // 2)
                            slot = container.mapTo(view, container.rect().center())
                            self.assertEqual(self.sample(view, slot), self.sample(view, center),
                                             (mode, view.objectName(), slot))
                        self.assertEqual(tools._options_header_row.isVisible(), mode == "compare")
                    w.grab().save(str(out / ("wordlist-" + str(light) + "-" + str(level) + ".png")))


    def test_running_current_signal_follows_header_privacy_immediately(self):
        from dataclasses import replace
        from PySide6.QtTest import QTest
        from modules.crack_services.models import CrackTarget, CrackProgress
        from modules.capture_services.privacy_mask import MASKED_TEXT
        from modules.main_pages.packet_capture.openwrt.privacy_header_view import eye_rect
        service = self.service
        work = self.window.page.crack_tab.work_page
        target = CrackTarget(target_id="privacy-fixture", hash_file="fixture.22000",
                             ssid="Private signal", bssid="a41122334455", status="running")
        service.snapshot = replace(service.snapshot, targets=(target,), current_index=0,
                                   task_state="running", progress=CrackProgress(current=1, total=10))
        service.snapshotChanged.emit(service.snapshot)
        self.settle()
        table, label = work.targets, work._status_values["target"]
        table.set_masked(False, False)
        self.assertEqual(label.text(), target.ssid)
        header = table.header()
        center = eye_rect(header._section_rect(2)).center()
        QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, center)
        self.assertEqual(label.text(), MASKED_TEXT)
        self.assertEqual(label.toolTip(), MASKED_TEXT)
        for state in ("running", "paused"):
            current = replace(target, ssid="Next private signal")
            service.snapshot = replace(service.snapshot, targets=(current,), task_state=state)
            service.snapshotChanged.emit(service.snapshot)
            self.assertEqual(label.text(), MASKED_TEXT)
            self.assertEqual(label.toolTip(), MASKED_TEXT)
            self.assertEqual(service.snapshot.targets[0].ssid, "Next private signal")
        table.set_masked(False, False)
        self.assertEqual(label.text(), "Next private signal")
        self.assertEqual(label.toolTip(), "Next private signal")
        table.set_masked(False, True)
        self.assertEqual(label.text(), MASKED_TEXT)
        service.snapshot = replace(service.snapshot, task_state="idle")

    def test_wordlist_filter_defaults_and_saved_unchecked_choice(self):
        page = self.window.page
        tabs = page.crack_tab
        tabs.tabs.setCurrentIndex(tabs.TAB_KEYS.index("tools"))
        self.settle()
        tools = tabs.tools_page
        self.assertTrue(tools.filter_length.isChecked())
        self.assertTrue(tools.filter_chinese.isChecked())
        tools.filter_length.setChecked(False)
        tools.filter_chinese.setChecked(False)
        self.settle()
        saved = page.settings_manager.load()["crack"]["wordlist_tools"]
        self.assertFalse(saved["filter_length"])
        self.assertFalse(saved["filter_chinese"])
        self.assertFalse(tabs.collect_settings()["wordlist_tools"]["filter_length"])

    def test_info_font_buttons_change_existing_and_new_text(self):
        from modules.config_manager import ConfigManager
        window = self.window
        for light in (True, False):
            if window.light_theme != light:
                window.toggle_theme()
            for scale in (100, 175):
                window.set_appearance(scale, "default", "ask")
                for panel in window.page.info_panels:
                    panel._info_font_delta = 0
                    panel.refresh_font()
                    panel.clear()
                    panel.append_info("Font size fixture", "warning")
                    box = panel.info_box
                    self.settle()
                    before = box.document().defaultFont().pointSizeF()
                    family = box.document().defaultFont().family()
                    foreground = box.document().firstBlock().begin().fragment().charFormat().foreground().color()
                    height = box.document().documentLayout().blockBoundingRect(box.document().firstBlock()).height()
                    panel.zoom_in_btn.click()
                    self.settle()
                    self.assertGreater(box.document().defaultFont().pointSizeF(), before)
                    self.assertEqual(box.document().defaultFont().family(), family)
                    self.assertEqual(box.document().firstBlock().begin().fragment().charFormat().foreground().color(), foreground)
                    self.assertGreater(box.document().documentLayout().blockBoundingRect(box.document().firstBlock()).height(), height)
                    panel.append_info("New text fixture", "info")
                    self.assertEqual(ConfigManager().load().getint("ui", "info_font_delta"), 0)
                    window.page.style_mgr.apply_scale()
                    self.assertGreater(box.document().defaultFont().pointSizeF(), before)
                    panel.zoom_out_btn.click()
                    self.settle()
                    self.assertAlmostEqual(box.document().defaultFont().pointSizeF(), before, delta=0.05)
                    self.assertIn("New text fixture", box.toPlainText())

    def test_password_notice_and_directory_options_save_independently(self):
        page = self.window.page
        tabs = page.crack_tab
        tabs.tabs.setCurrentIndex(tabs.TAB_KEYS.index("settings"))
        self.settle()
        settings = tabs.settings_page
        self.assertTrue(settings.notify_on_cracked.isChecked())
        self.assertEqual(settings.notify_on_cracked.text(), "跑出密码后弹窗通知")
        for notify, directory in ((False, True), (True, False), (False, False), (True, True)):
            settings.notify_on_cracked.setChecked(notify)
            settings.auto_open_dir.setChecked(directory)
            self.settle()
            saved = page.settings_manager.load()["crack"]
            self.assertEqual(saved["notify_on_cracked"], notify)
            self.assertEqual(saved["auto_open_dir"], directory)
            settings.load_settings(saved)
            self.assertEqual(settings.notify_on_cracked.isChecked(), notify)
            self.assertEqual(settings.auto_open_dir.isChecked(), directory)

    def test_info_font_ignores_old_saved_delta_on_new_window(self):
        from modules.config_manager import ConfigManager
        from modules.desktop_shell.crack_application import CrackWindow
        from modules.crack_services.crack_service import CrackService
        config = ConfigManager().load()
        config.set("ui", "info_font_delta", "8")
        ConfigManager().save(config)
        service = CrackService(self.app)
        window = CrackWindow(service, smoke=True)
        try:
            panel = window.page.crack_info_panel
            self.assertEqual(panel._info_font_delta, 0)
            self.assertEqual(panel.info_box.document().defaultFont().pointSizeF(), window.scale_manager.font_pt())
            panel.zoom_in_btn.click()
            self.assertEqual(panel._info_font_delta, 1)
            self.assertEqual(ConfigManager().load().getint("ui", "info_font_delta"), 8)
        finally:
            window.page.dispose()
            service.shutdown()
            window._exiting = True
            window.close()
            window.deleteLater()
            service.deleteLater()

    def test_output_defaults_and_custom_paths(self):
        from modules.config_manager import USER_DOWNLOADS_TOKEN
        manager = self.window.page.settings_manager
        for absolute in (False, True):
            def old(name):
                path = USER_DOWNLOADS_TOKEN + "/跑包工具/" + name
                return str(manager.resolve_path(path)) if absolute else path
            data = manager.normalize({"crack": {"output_dir": old("跑包"),
                                     "wordlist_tools": {"output_dir": old("字典")}}})["crack"]
            self.assertEqual(manager.resolve_path(data["output_dir"]),
                             manager.resolve_path(USER_DOWNLOADS_TOKEN + "/跑包"))
            self.assertEqual(manager.resolve_path(data["wordlist_tools"]["output_dir"]),
                             manager.resolve_path(USER_DOWNLOADS_TOKEN + "/字典去重"))
        custom = str(self.root / "custom" / "跑包")
        wordlist = str(self.root / "custom" / "dictionary")
        data = manager.normalize({"crack": {"output_dir": custom, "wordlist_tools": {"output_dir": wordlist}}})["crack"]
        self.assertEqual(manager.resolve_path(data["output_dir"]), Path(custom))
        self.assertEqual(manager.resolve_path(data["wordlist_tools"]["output_dir"]), Path(wordlist))

    def test_workload_selection_persists_in_both_modes(self):
        from PySide6.QtTest import QTest
        page = self.window.page
        page.crack_tab.tabs.setCurrentIndex(page.crack_tab.TAB_KEYS.index("settings"))
        self.settle()
        settings = page.crack_tab.settings_page
        for radio in (settings.cpu_radio, settings.gpu_radio):
            radio.setChecked(True)
            self.settle()
            combo = settings.workload_combo
            self.assertTrue(combo.isEnabled())
            combo.setFocus()
            QTest.keyClick(combo, Qt.Key_Home)
            QTest.keyClick(combo, Qt.Key_Down)
            self.settle()
            self.assertEqual(combo.currentIndex(), 1)
            saved = page.settings_manager.load()["crack"]
            self.assertEqual(saved["workload"], 2)
            self.assertEqual(page.crack_tab.collect_settings()["workload"], 2)
            settings.load_settings(saved)
            self.assertEqual(combo.currentIndex(), 1)
            combo.setCurrentIndex(2)

    def test_progress_title_never_shows_outside_layout(self):
        from modules.crack_services.models import CrackProgress
        from PySide6.QtCore import QObject, QEvent
        class ShowRecorder(QObject):
            def __init__(self):
                super().__init__()
                self.shows = 0
            def eventFilter(self, watched, event):
                if event.type() == QEvent.Show:
                    self.shows += 1
                return False
        progress = self.window.page.crack_tab.work_page.progress
        recorder = ShowRecorder()
        progress.title_label.installEventFilter(recorder)
        for title, state in (("准备跑包", "starting"), ("正在处理", "running"), ("", "idle")):
            progress.apply_progress(CrackProgress(title=title, current=1, total=10, indeterminate=False), state)
            self.settle()
            self.assertTrue(progress.title_label.isHidden())
        self.assertEqual(recorder.shows, 0)
        self.assertFalse(progress.progress_bar.isTextVisible())

    def test_dialog_families_have_frame_scale_and_center(self):
        w = self.window
        out = Path("build/ui-review")
        out.mkdir(parents=True, exist_ok=True)
        from types import SimpleNamespace
        job = FakeExportJob()
        factories = (
            lambda: ConfirmDialog("确认", "确认本次操作？", w, remember_option_text="记住选择"),
            lambda: MessageDialog("提示", "这是一条提示。", w),
            lambda: MessageDialog("详细信息", "合成测试信息\n" * 30, w),
            lambda: GroupNameDialog("合成测试分组", w),
            lambda: CrackResultDialog("合成目标", "fixture-only", "C:/fixture/result.txt", w),
            lambda: SsidConfirmDialog(["C:/fixture/input.cap"], w),
            lambda: ExportPackageDialog([], parent=w, precomputed_formats=[]),
            lambda: DictionaryHashProgressDialog(Event(), w),
            lambda: DictionaryDuplicateDialog([], lambda: True, w),
            lambda: DictionaryDuplicateReportDialog([], w),
            lambda: DictionaryMoveProgressDialog(SimpleNamespace(cancel=Event()), w),
            lambda: ExportProgressDialog(job, self.service, w),
        )
        for light in (True, False):
            if w.light_theme != light:
                w.toggle_theme()
            for level in (100, 175):
                w.set_appearance(level, "default", "ask")
                w.showMaximized()
                self.settle()
                for index, factory in enumerate(factories):
                    dialog = factory()
                    try:
                        dialog.show()
                        self.settle()
                        print("DIALOG", type(dialog).__name__, light, level, flush=True)
                        frame = dialog.window_frame.grab().toImage()
                        self.assertGreater(frame.pixelColor(frame.width() // 2, frame.height() - 3).alpha(), 0)
                        self.assertFalse(dialog.close_btn.icon().isNull())
                        self.assertEqual(dialog.close_btn.iconSize().width(), w.scale_manager.px(20))
                        available = dialog.screen().availableGeometry()
                        self.assertTrue(available.contains(dialog.geometry().center()))
                        for button in dialog.findChildren(QPushButton):
                            if button.isVisible() and button.text():
                                self.assertGreaterEqual(button.height(), button.fontMetrics().height() + 4)
                        for scroll in dialog.findChildren(QScrollArea):
                            content = scroll.widget()
                            if content and content.isVisible():
                                color = self.sample(dialog, content.mapTo(dialog, QPoint(content.width() - 5, content.height() - 5)))
                                if not light:
                                    self.assertLess(int(color[1:3], 16), 100, color)
                        if isinstance(dialog, ExportPackageDialog):
                            check = dialog.partial_check
                            self.assertLess(check.mapTo(dialog, check.rect().bottomLeft()).y(),
                                            dialog.dir_edit.mapTo(dialog, QPoint()).y())
                        if index in (0, 6, 8):
                            dialog.grab().save(str(out / ("dialog-" + str(index) + "-" + str(light) + "-" + str(level) + ".png")))
                        QDialog.reject(dialog)
                        self.settle()
                        self.assertTrue(w.isMaximized())
                    finally:
                        dialog.hide()
                        dialog.deleteLater()
                        self.app.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
