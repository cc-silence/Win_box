"""验证主窗口和依赖页入口的进度条绘制一致。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import unittest
import math
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication,QWidget
from PySide6.QtGui import QFontDatabase,QFont
from modules.common_widgets.task_progress_dialog import TaskProgressDialog
from modules.desktop_shell.startup_firewall_presenter import _AuditDialog
from modules.dialog_theme import task_progress_stylesheet
from modules.ui_scale_manager import UiScaleManager

class ProgressAppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
        cls.app.setFont(QFont('Microsoft YaHei',10))
    def test_theme_and_height_are_identical_without_page_styles(self):
        output=Path('tmp/progress-style-review');output.mkdir(parents=True,exist_ok=True)
        for light in (True,False):
            for scale in UiScaleManager.GLOBAL_LEVELS:
                with self.subTest(light=light,scale=scale):
                    owner=QWidget();manager=UiScaleManager(scale);manager.publish(owner)
                    marker='QDialog { background: #f5f6fa; }' if light else 'QDialog { background: #181b1f; }'
                    def apply(dialog,parent):dialog.setStyleSheet(marker)
                    with patch('modules.common_widgets.task_progress_dialog.apply_common_dialog_theme',side_effect=apply):
                        firewall=_AuditDialog('Firewall',parent=owner,show_immediately=False)
                        installer=TaskProgressDialog('Install',parent=owner,show_immediately=False)
                    for dialog in (firewall,installer):
                        dialog.update_stage('Checking...');dialog.show()
                    self.app.processEvents()
                    self.assertEqual(firewall.bar.height(),math.ceil(6*scale/100))
                    self.assertEqual(firewall.bar.height(),installer.bar.height())
                    self.assertIn(task_progress_stylesheet(light,manager),firewall.bar.styleSheet())
                    for dialog in (firewall,installer):dialog.update_progress({'completed':1,'total':2})
                    self.app.processEvents()
                    a=firewall.bar.grab().toImage();b=installer.bar.grab().toImage()
                    self.assertEqual(a.pixelColor(a.width()//4,a.height()//2),b.pixelColor(b.width()//4,b.height()//2))
                    expected='#5ba0e0' if light else '#0078d4'
                    self.assertEqual(a.pixelColor(a.width()//4,a.height()//2).name(),expected)
                    if scale in (100,175):
                        firewall.update_stage('Checking firewall rules...')
                        self.app.processEvents()
                        firewall.grab().save(str(output/f'firewall_{light}_{scale}.png'))
                    firewall.finish(True);installer.finish(True);owner.deleteLater()


    def test_content_height_tracks_text_buttons_theme_and_scale(self):
        """\u9a8c\u8bc1\u68c0\u67e5\u3001\u4e0b\u8f7d\u548c\u5931\u8d25\u72b6\u6001\u7684\u5b9e\u9645\u6362\u884c\u9ad8\u5ea6\u3002"""
        import tempfile
        from modules.config_manager import ConfigManager
        from modules.dialog_theme import build_base_stylesheet
        with tempfile.TemporaryDirectory() as directory:
            config = ConfigManager(Path(directory) / 'settings.ini')
            output = Path('tmp/progress-style-review')
            output.mkdir(parents=True, exist_ok=True)
            for light in (True, False):
                for level in UiScaleManager.GLOBAL_LEVELS:
                    with self.subTest(light=light, scale=level):
                        owner = QWidget()
                        scale = UiScaleManager(level)
                        scale.publish(owner)
                        stylesheet = build_base_stylesheet(config, light, scale_manager=scale)
                        def apply(dialog, parent):
                            dialog.setStyleSheet(stylesheet)
                        with patch('modules.common_widgets.task_progress_dialog.apply_common_dialog_theme', side_effect=apply):
                            dialog = _AuditDialog('\u9632\u706b\u5899\u68c0\u67e5', parent=owner, show_immediately=False)
                        dialog.cancel_button.hide()
                        dialog.update_stage('\u6b63\u5728\u68c0\u67e5\u9632\u706b\u5899\u89c4\u5219\u2026\u2026')
                        dialog.show()
                        self.app.processEvents()
                        QCoreApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                        self.app.processEvents()
                        short_height, width = dialog.height(), dialog.width()
                        self.assertLess(short_height, scale.px(240))
                        self.assertEqual(short_height, dialog.layout().totalHeightForWidth(width))
                        if level == 100:
                            dialog.grab().save(str(output / f'compact_firewall_{light}.png'))
                        dialog.path_label.setText('\u6293\u5305\u4f9d\u8d56\u5305\uff1a124.81 MB')
                        dialog.path_label.show()
                        dialog.cancel_button.show()
                        dialog.progress_formatter = lambda done, total: '12.00 MB / 124.81 MB (10%)\n\u4e0b\u8f7d\u901f\u5ea6\uff1a1.50 MB/s'
                        dialog.update_progress({'completed': 12, 'total': 125})
                        self.app.processEvents()
                        QCoreApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                        self.app.processEvents()
                        download_height = dialog.height()
                        self.assertGreater(download_height, short_height)
                        self.assertEqual(dialog.width(), width)
                        self.assertGreaterEqual(dialog.message.height(), dialog.message.heightForWidth(dialog.message.width()))
                        if level == 100:
                            dialog.grab().save(str(output / f'compact_download_{light}.png'))
                        dialog.path_label.hide()
                        dialog.cancel_button.hide()
                        dialog.update_stage('\u6b63\u5728\u68c0\u67e5\u9632\u706b\u5899\u89c4\u5219\u2026\u2026')
                        self.app.processEvents()
                        QCoreApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                        self.app.processEvents()
                        self.assertEqual(dialog.height(), short_height)
                        dialog.cancel_button.show()
                        dialog.finish(False, '\u4e0b\u8f7d\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u8fde\u63a5\u540e\u91cd\u8bd5\u3002' * 12)
                        self.app.processEvents()
                        QCoreApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                        self.app.processEvents()
                        self.assertGreater(dialog.height(), download_height)
                        self.assertEqual(dialog.width(), width)
                        self.assertGreaterEqual(dialog.message.height(), dialog.message.heightForWidth(dialog.message.width()))
                        self.assertLessEqual(dialog.bar.geometry().bottom(), dialog.cancel_button.geometry().top())
                        dialog.accept()
                        dialog.deleteLater()
                        owner.deleteLater()
                        self.app.processEvents()
                        QCoreApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                        self.app.processEvents()

if __name__=='__main__':unittest.main()
