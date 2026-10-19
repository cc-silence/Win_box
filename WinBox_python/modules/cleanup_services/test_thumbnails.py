"""Thumbnail cleanup regression; only temporary fixture files are deleted."""
import ctypes
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from modules.cleanup_services.catalog import SPECS, load_rules
from modules.cleanup_services.engine import CleanupEngine
from modules.config_manager import BASE_DIR


class ThumbnailTests(unittest.TestCase):
    """\u9a8c\u8bc1\u7f29\u7565\u56fe\u5339\u914d\u8303\u56f4\u548c\u5360\u7528\u8df3\u8fc7\uff0c\u4e0d\u63a5\u89e6\u771f\u5b9e\u8d44\u6e90\u7ba1\u7406\u5668\u7f13\u5b58\u3002"""
    def setUp(self):
        self.spec = next(s for s in SPECS if s.key == 'windows_thumbnails')
        self.rules = {self.spec.key: load_rules(BASE_DIR / 'bin/cleanup')[self.spec.key]}

    def test_optional_category_visible_and_selectable_in_both_themes(self):
        from modules.main_pages.system_cleanup_page import SystemCleanupPage
        from modules.ui_scale_manager import UiScaleManager
        self.assertFalse(self.spec.recommended)
        self.assertFalse(self.rules[self.spec.key][0].recursive)
        self.assertEqual(self.spec.processes, ())
        app = QApplication.instance() or QApplication([])
        UiScaleManager().apply_application_font(app)
        for light in (True, False):
            page = SystemCleanupPage(light_theme=light)
            try:
                row = next(i for i, s in enumerate(SPECS) if s.key == self.spec.key)
                item = page.table.item(row, 0)
                self.assertEqual(item.text(), 'Windows \u7f29\u7565\u56fe\u7f13\u5b58')
                self.assertEqual(item.checkState(), Qt.Unchecked)
                page.stats = {self.spec.key: {'count': 1, 'size': 12}}
                item.setCheckState(Qt.Checked)
                self.assertIn(self.spec.key, page.selected_keys())
            finally:
                page.close()
                page.deleteLater()
                app.processEvents()

    def test_only_thumbnail_databases_in_exact_directory_are_deleted(self):
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory)
            explorer = local / 'Microsoft/Windows/Explorer'
            explorer.mkdir(parents=True)
            remove = [explorer / 'thumbcache_96.db', explorer / 'THUMBCACHE_256.DB']
            keep = [explorer / 'iconcache_96.db', explorer / 'other.db',
                    explorer / 'thumbcache_96.db-journal',
                    explorer / 'nested/thumbcache_96.db',
                    local / 'Microsoft/Windows/thumbcache_96.db']
            for path in remove + keep:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture payload')
            engine = CleanupEngine(self.rules, {'LocalAppData': str(local)},
                                   process_check=lambda _: self.fail('Do not stop or block Explorer'))
            try:
                with patch('modules.cleanup_services.engine.SPECS', (self.spec,)):
                    stats = engine.scan(Event(), lambda _: None)
                    self.assertEqual(stats[self.spec.key]['count'], 2)
                    result = engine.clean((self.spec.key,), Event(), lambda _: None)
                self.assertEqual(result['count'], 2)
                self.assertFalse(any(path.exists() for path in remove))
                self.assertTrue(all(path.exists() for path in keep))
            finally:
                engine.close()

    def test_locked_database_is_skipped_without_forcing_shell_close(self):
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory)
            explorer = local / 'Microsoft/Windows/Explorer'
            explorer.mkdir(parents=True)
            locked = explorer / 'thumbcache_96.db'
            locked.write_bytes(b'locked thumbnail database')
            engine = CleanupEngine(self.rules, {'LocalAppData': str(local)})
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong,
                                          ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
            kernel.CreateFileW.restype = ctypes.c_void_p
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel.CreateFileW(str(locked), 0x80000000, 1, None, 3, 0, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            try:
                with patch('modules.cleanup_services.engine.SPECS', (self.spec,)):
                    engine.scan(Event(), lambda _: None)
                    result = engine.clean((self.spec.key,), Event(), lambda _: None)
                self.assertEqual(result['count'], 0)
                self.assertEqual(result['skipped'], 1)
                self.assertTrue(locked.exists())
            finally:
                kernel.CloseHandle(handle)
                engine.close()


if __name__ == '__main__':
    unittest.main()
