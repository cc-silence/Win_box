"""验证主窗口和依赖页入口的进度条绘制一致。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import unittest
import math
from pathlib import Path
from unittest.mock import patch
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

if __name__=='__main__':unittest.main()
