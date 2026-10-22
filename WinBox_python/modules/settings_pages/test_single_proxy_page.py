"""单套代理页的保存、取消、导入和明暗主题回归。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication, QWidget, QLineEdit, QLabel
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QFontDatabase, QFont

from modules.config_services.proxy_config_manager import ProxyConfigManager
from modules.settings_pages.proxy_settings_page import build_proxy_page
from modules.ui_scale_manager import UiScaleManager
from modules.dialog_theme import fallback_settings_stylesheet

APP = QApplication.instance() or QApplication([])
# 离屏插件不自动枚举 Windows 字体，显式加载仅用于测试渲染。
for filename in ('msyh.ttc', 'segoeui.ttf'):
    font_path = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts' / filename
    if font_path.is_file():
        QFontDatabase.addApplicationFont(str(font_path))
APP.setFont(QFont('Microsoft YaHei', 10))


class SingleProxyPageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'proxy.json'
        self.windows = []

    def tearDown(self):
        for window, page in self.windows:
            page.close()
            page.deleteLater()
            window.pages.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def page(self):
        parent = QWidget()
        window = SimpleNamespace(pages=parent, scale_manager=UiScaleManager.for_widget(parent), proxy_config_manager=ProxyConfigManager(self.path))
        page = build_proxy_page(window)
        self.windows.append((window, page))
        edits = page.findChildren(QLineEdit)
        self.assertEqual(len(edits), 4)
        for label in page.findChildren(QLabel):
            self.assertNotIn('一级', label.text())
            self.assertNotIn('二级', label.text())
        return window, page, edits

    def test_save_discard_and_reopen(self):
        window, page, edits = self.page()
        for edit, value in zip(edits, ('127.0.0.1','8580','127.0.0.1','9150')):
            edit.setText(value)
        self.assertTrue(window._proxy_save_fn())
        edits[3].setText('9999')
        window._proxy_discard_fn()
        self.assertEqual(edits[3].text(), '9150')
        reopened, page, edits = self.page()
        self.assertEqual([edit.text() for edit in edits], ['127.0.0.1','8580','127.0.0.1','9150'])
        self.assertFalse(reopened._proxy_save_fn())

    def test_import_old_schema_can_be_cancelled(self):
        window, page, edits = self.page()
        window._proxy_replace_imported_data({'secondary': {'socks_host':'127.0.0.1','socks_port':'9150'}})
        self.assertEqual(edits[3].text(), '9150')
        self.assertFalse(self.path.exists())
        window._proxy_discard_fn()
        self.assertEqual(edits[3].text(), '')
        self.assertFalse(self.path.exists())
        window._proxy_replace_imported_data({'http_host':'localhost','http_port':'8580'})
        window._proxy_save_fn()
        self.assertEqual(ProxyConfigManager(self.path).get_http_url(), 'http://localhost:8580')

    def test_invalid_proxy_keeps_edit_session(self):
        window, page, edits = self.page()
        edits[0].setText('localhost')
        edits[1].setText('0')
        with self.assertRaises(ValueError):
            window._proxy_save_fn()
        self.assertFalse(self.path.exists())
        self.assertEqual(edits[0].text(), 'localhost')

    def test_http_port_empty_does_not_block_socks_save(self):
        window, page, edits = self.page()
        for edit, value in zip(edits, ('127.0.0.1','','127.0.0.1','1082')):
            edit.setText(value)
        self.assertTrue(window._proxy_save_fn())
        manager = ProxyConfigManager(self.path)
        self.assertEqual(manager.get_http_url(), '')
        self.assertEqual(manager.get_socks_url(), 'socks5h://127.0.0.1:1082')
        reopened, page, edits = self.page()
        self.assertEqual([edit.text() for edit in edits], ['127.0.0.1','','127.0.0.1','1082'])

    def test_light_dark_layout(self):
        output = Path(__file__).resolve().parents[3] / '.tmp/proxy-page-preview'
        output.mkdir(parents=True, exist_ok=True)
        for light in (False, True):
            window, page, edits = self.page()
            window.pages.setStyleSheet(fallback_settings_stylesheet(light_theme=light))
            window.pages.resize(680,400)
            page.resize(680,400)
            window.pages.show()
            page.show()
            APP.processEvents()
            for edit in edits:
                self.assertTrue(edit.isVisible())
                self.assertGreater(edit.width(), 100)
                self.assertGreater(edit.height(), 15)
            self.assertTrue(page.grab().save(str(output / ('light.png' if light else 'dark.png'))))


if __name__ == '__main__':
    unittest.main()
