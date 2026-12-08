"""Offline checks for download presentation and widget lifetime."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch,Mock
from PySide6.QtWidgets import QApplication,QTableWidget,QPushButton,QProgressBar,QWidget
from PySide6.QtCore import QCoreApplication,QEvent
from PySide6.QtGui import QPalette
from modules.config_manager import ConfigManager
from modules.ui_scale_manager import UiScaleManager
from modules.main_pages.status_widget_factory import build_status_widget
from modules.main_pages.download.download_status import *
from modules.main_pages.download.download_row_builder import DownloadRowBuilder
from modules.main_pages.software_download_page import SoftwareDownloadPage
from modules.common_widgets.overflow_marquee_label import OverflowMarqueeLabel
from modules.common_widgets.sweep_button import SweepButton
from modules.main_pages.base_page_styles import light_base_page_stylesheet,dark_base_page_stylesheet

class PresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_shared_table_grid_uses_subtle_theme_colors(self):
        from PySide6.QtGui import QColor
        for light in (False,True):
            expected=QColor("#dce4ee" if light else "#252b32")
            for level in (100,125,150,175):
                for name in ("softwareDownloadTable","softwareUpdateTable","captureAccessPointTable"):
                    with self.subTest(light=light,level=level,name=name):
                        scale=UiScaleManager(level)
                        table=QTableWidget(2,2);table.setObjectName(name)
                        table.setShowGrid(False)
                        table.setStyleSheet(light_base_page_stylesheet('',scale) if light else dark_base_page_stylesheet(scale))
                        table.horizontalHeader().hide();table.verticalHeader().hide()
                        table.setColumnWidth(0,scale.px(100));table.setColumnWidth(1,scale.px(100))
                        table.setRowHeight(0,scale.px(40));table.setRowHeight(1,scale.px(40))
                        table.resize(scale.px(220),scale.px(100));table.show();self.app.processEvents()
                        self.assertTrue(table.showGrid())
                        image=table.viewport().grab().toImage();ratio=image.devicePixelRatio()
                        x=table.columnViewportPosition(1)-1;y=table.rowHeight(0)//2
                        self.assertEqual(image.pixelColor(round(x*ratio),round(y*ratio)),expected)
                        x=scale.px(10);y=table.rowViewportPosition(1)-1
                        self.assertEqual(image.pixelColor(round(x*ratio),round(y*ratio)),expected)
                        table.close();table.deleteLater()
                        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_current_version_unknown_is_display_only(self):
        for value in (None,"","--","unknown","\u65e0\u6cd5\u4f7f\u7528exe\u8bfb\u53d6","\u672a\u68c0\u6d4b\u5230\u672c\u5730\u5b89\u88c5\u7684exe\u6587\u4ef6"):
            self.assertEqual(current_version_display(value),"\u672a\u77e5")
        self.assertEqual(current_version_display("153.5.0"),"153.5.0")

    def test_status_actions_have_no_manual_queue(self):
        for status in (STATUS_DONE,STATUS_WAITING,STATUS_READY_DOWNLOAD,STATUS_MANUAL_DECISION):
            frame=build_status_widget({"id":"fixture","status":status,"node":{},"download_mode":"direct"},None,True,UiScaleManager(),ConfigManager(),{})
            texts=[b.text() for b in frame.findChildren(QPushButton)]
            self.assertFalse(any("\u961f\u5217" in text for text in texts),texts)
            if status==STATUS_DONE:self.assertEqual(texts,["\u6253\u5f00\u4e0b\u8f7d\u76ee\u5f55"])
            frame.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_progress_update_reuses_controls(self):
        table=QTableWidget(1,7)
        row={"id":"fixture","status":STATUS_DOWNLOADING,"progress_percent":1,"download_speed":0}
        widget=build_status_widget(row,table,True,UiScaleManager(),ConfigManager(),{})
        table.setCellWidget(0,6,widget)
        page=SimpleNamespace(table=table,_row_for_data=lambda row:0,_build_status_widget=Mock(side_effect=AssertionError("Do not rebuild")),_auto_action_coordinator=SimpleNamespace(stop=Mock()))
        bar=widget.findChild(QProgressBar)
        for i in range(100):
            row["progress_percent"]=i
            SoftwareDownloadPage._set_status(page,row,STATUS_DOWNLOADING,i)
        self.assertIs(table.cellWidget(0,6),widget)
        self.assertEqual(bar.value(),9900)
        page._auto_action_coordinator.stop.assert_not_called()
        table.deleteLater()

    def test_version_font_matches_table_both_themes_all_scales(self):
        for light in (False,True):
            for level in (100,125,150,175):
                scale=UiScaleManager(level)
                table=QTableWidget(1,7)
                table.setObjectName("softwareDownloadTable")
                table.setStyleSheet(light_base_page_stylesheet("",scale) if light else dark_base_page_stylesheet(scale))
                table.ensurePolished()
                page=SimpleNamespace(table=table)
                builder=DownloadRowBuilder(page)
                builder.set_row_text(0,1,"153.5.0",{"row":0})
                label=table.cellWidget(0,1)
                label.ensurePolished()
                self.assertEqual(label.font().pointSizeF(),table.font().pointSizeF())
                self.assertEqual(label.fontMetrics().height(),table.fontMetrics().height())
                self.assertEqual(label._text_color,table.palette().color(QPalette.Text))
                table.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_marquee_layout_cached_until_font_or_width_changes(self):
        label=OverflowMarqueeLabel("long-version-1234567890")
        label.resize(50,50)
        with patch.object(label,"_calculate_lines",wraps=label._calculate_lines) as calculate:
            label._layout_key=None
            for _ in range(100):label._display_lines()
            self.assertEqual(calculate.call_count,1)
            font=label.font();font.setPointSize(font.pointSize()+2);label.setFont(font)
            label._display_lines()
            self.assertEqual(calculate.call_count,2)
        label.deleteLater()

    def test_hidden_button_pauses_and_restores_animation(self):
        parent=QWidget();button=SweepButton("fixture",parent)
        button.set_guided_mode(True)
        self.assertFalse(button._timer.isActive())
        parent.show();self.app.processEvents()
        self.assertTrue(button._timer.isActive())
        parent.hide();self.app.processEvents()
        self.assertFalse(button._timer.isActive())
        parent.show();self.app.processEvents()
        self.assertTrue(button._timer.isActive())
        parent.hide();parent.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_breathing_can_be_reenabled_and_hidden_animation_pauses(self):
        parent=QWidget();button=SweepButton("fixture",parent)
        parent.show();self.app.processEvents()
        for _ in range(3):
            button.set_breathing(True)
            parent.hide();self.app.processEvents()
            self.assertNotEqual(button._breath_anim.state(),button._breath_anim.Running)
            parent.show();self.app.processEvents()
            self.assertEqual(button._breath_anim.state(),button._breath_anim.Running)
            button.set_breathing(False)
            self.assertIsNone(button._breath_effect)
        parent.hide();parent.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_page_package_import_does_not_load_update_or_settings_runtime(self):
        import subprocess,sys
        result=subprocess.run([sys.executable,"-c",
            "import sys; import modules.main_pages; "
            "assert 'modules.main_pages.software_update_page' not in sys.modules; "
            "assert 'modules.settings_window' not in sys.modules; "
            "from modules.main_pages import SoftwareDownloadPage; "
            "assert 'modules.main_pages.software_update_page' not in sys.modules; "
            "assert 'py7zr' not in sys.modules; print('lazy imports ok')"],
            capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_resume_all_does_not_resubmit_already_waiting_tasks(self):
        from modules.main_pages.download.download_operations import DownloadOperationsCoordinator
        page=SimpleNamespace(row_by_id={"waiting":{"status":STATUS_WAITING},"paused":{"status":STATUS_PAUSED}},
            resume_single=Mock(),download_single=Mock(),_append_info=Mock())
        coordinator=DownloadOperationsCoordinator.__new__(DownloadOperationsCoordinator)
        coordinator._page=page
        coordinator.resume_all()
        page.resume_single.assert_called_once_with("paused")
        page.download_single.assert_not_called()

    def test_completed_scan_only_rebuilds_changed_rows(self):
        from pathlib import Path
        row={"id":"fixture","node":{},"status":STATUS_NOT_CHECKED}
        table=SimpleNamespace(setCellWidget=Mock())
        scanner=SimpleNamespace(scan_completed_packages=Mock(return_value={}))
        from configparser import ConfigParser
        config=ConfigParser()
        config.read_dict({"download":{"download_dir":str(Path("unused"))}})
        manager=SimpleNamespace(load=lambda **kwargs:config,normalized_download_dir=lambda value:Path(value))
        page=SimpleNamespace(rows=[row],package_scanner=scanner,table=table,download_manager=manager,
            _row_for_data=lambda row:0,_append_info=Mock(),
            _build_status_widget=Mock(return_value="widget"))
        page._row_builder=SimpleNamespace(refresh_status_widget=Mock())
        SoftwareDownloadPage._refresh_completed_package_states(page)
        page._row_builder.refresh_status_widget.assert_not_called()
        scanner.scan_completed_packages.return_value={"fixture":[Path("package.zip")]}
        SoftwareDownloadPage._refresh_completed_package_states(page)
        SoftwareDownloadPage._refresh_completed_package_states(page)
        self.assertEqual(page._row_builder.refresh_status_widget.call_count,1)
        scanner.scan_completed_packages.return_value={}
        SoftwareDownloadPage._refresh_completed_package_states(page)
        self.assertEqual(page._row_builder.refresh_status_widget.call_count,2)
        row["status"]=STATUS_DOWNLOADING
        scanner.scan_completed_packages.return_value={"fixture":[Path("other.zip")]}
        SoftwareDownloadPage._refresh_completed_package_states(page)
        self.assertEqual(page._row_builder.refresh_status_widget.call_count,2)

if __name__=="__main__":unittest.main()
