"""SP download cache regressions; deletion is confined to temporary fixtures."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from modules.cleanup_services.catalog import SPECS, FileRule, load_rules
from modules.cleanup_services.engine import CleanupEngine
from modules.config_manager import BASE_DIR


class SpDownloadCacheTests(unittest.TestCase):
    """\u6838\u5bf9\u9ed8\u8ba4\u52fe\u9009\u548c\u56fa\u5b9a\u76ee\u5f55\u8fb9\u754c\uff0c\u4e0d\u8bbf\u95ee\u771f\u5b9e SP \u7f13\u5b58\u3002"""
    def setUp(self):
        self.spec = next(spec for spec in SPECS if spec.key == 'sp_download_cache')

    def test_catalog_and_page_default_checked_in_both_themes(self):
        from modules.main_pages.system_cleanup_page import SystemCleanupPage
        from modules.ui_scale_manager import UiScaleManager
        self.assertEqual(self.spec.title, 'sp\u4e0b\u8f7d\u7f13\u5b58')
        self.assertTrue(self.spec.recommended)
        self.assertEqual(self.spec.age_days, 0)
        self.assertEqual(self.spec.processes, ())
        rules = load_rules(BASE_DIR / 'bin/cleanup')[self.spec.key]
        self.assertEqual(rules, (FileRule('C:/software/simproxy/temp', ('*',), True),))
        app = QApplication.instance() or QApplication([])
        UiScaleManager().apply_application_font(app)
        for light in (False, True):
            page = SystemCleanupPage(light_theme=light)
            try:
                row = next(i for i, spec in enumerate(SPECS) if spec.key == self.spec.key)
                item = page.table.item(row, 0)
                self.assertEqual(item.text(), self.spec.title)
                self.assertEqual(item.checkState(), Qt.Checked)
                page.stats = {self.spec.key: {'count': 1, 'size': 12}}
                self.assertIn(self.spec.key, page.selected_keys())
            finally:
                page.close()
                page.deleteLater()
                app.processEvents()

    def test_all_file_types_and_recent_files_cleaned_without_parent_or_sibling(self):
        with tempfile.TemporaryDirectory(prefix='winbox-sp-cache-test-') as directory:
            root = Path(directory)
            cache = root / 'simproxy/temp'
            cache.mkdir(parents=True)
            files = []
            for relative in ('installer.exe', 'cover.jpg', 'nested/package.zip', '.cache-index'):
                path = cache / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'cached payload')
                files.append(path)
            keep = root / 'simproxy/config/settings.json'
            keep.parent.mkdir()
            keep.write_bytes(b'user settings')
            other = root / 'simproxy/temp-other'
            other.mkdir()
            (other / 'keep.exe').write_bytes(b'not cache')
            rules = {self.spec.key: (FileRule(str(cache), ('*',), True),)}
            engine = CleanupEngine(rules, {})
            try:
                with patch('modules.cleanup_services.engine.SPECS', (self.spec,)):
                    stats = engine.scan(Event(), lambda _: None)
                    self.assertEqual(stats[self.spec.key]['count'], len(files))
                    self.assertTrue(all(p.exists() for p in files))
                    result = engine.clean((self.spec.key,), Event(), lambda _: None)
                self.assertEqual(result['count'], len(files))
                self.assertEqual(result['skipped'], 0)
                self.assertFalse(any(p.exists() for p in files))
                self.assertTrue(cache.is_dir())
                self.assertEqual(keep.read_bytes(), b'user settings')
                self.assertEqual((other / 'keep.exe').read_bytes(), b'not cache')
            finally:
                engine.close()

    def test_changed_cache_and_files_created_after_scan_are_kept(self):
        with tempfile.TemporaryDirectory(prefix='winbox-sp-cache-change-') as directory:
            cache = Path(directory)
            changing = cache / 'downloading.exe'
            changing.write_bytes(b'partial')
            engine = CleanupEngine({self.spec.key: (FileRule(str(cache), ('*',), True),)}, {})
            try:
                with patch('modules.cleanup_services.engine.SPECS', (self.spec,)):
                    engine.scan(Event(), lambda _: None)
                    changing.write_bytes(b'additional downloaded bytes')
                    added = cache / 'new-download.exe'
                    added.write_bytes(b'new')
                    result = engine.clean((self.spec.key,), Event(), lambda _: None)
                self.assertEqual(result['count'], 0)
                self.assertEqual(result['skipped'], 1)
                self.assertTrue(changing.exists())
                self.assertTrue(added.exists())
            finally:
                engine.close()


if __name__ == '__main__':
    unittest.main()
