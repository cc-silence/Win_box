"""扫描反馈与保护边界回归，仅使用隔离目录。"""
from dataclasses import replace
from pathlib import Path
from threading import Event
import tempfile
import time
import unittest
from unittest.mock import patch
from modules.cleanup_services.catalog import SPECS, FileRule
from modules.cleanup_services.engine import CleanupEngine, Cancelled, walk_files

class ScanProgressTests(unittest.TestCase):
    """无匹配文件也应反馈，保护目录和取消保持有效。"""
    def test_unmatched_entries_report_live_folder_and_allow_cancel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for i in range(40):
                (root / (str(i) + '.txt')).write_bytes(b'fixture')
            spec = replace(SPECS[0], age_days=0)
            engine = CleanupEngine({spec.key: (FileRule(str(root), ('*.tmp',), True),)}, {}, selected_keys=[spec.key])
            reports = []
            ticks = iter(i * 0.05 for i in range(10000))
            try:
                with patch('modules.cleanup_services.engine.SPECS', (spec,)), patch('modules.cleanup_services.engine.time.monotonic', side_effect=lambda: next(ticks)):
                    result = engine.scan(Event(), reports.append)
                live = [r for r in reports if r.get('folder')]
                self.assertGreater(len(live), 2)
                self.assertTrue(all(r['folder'] == str(root) for r in live))
                self.assertGreater(live[-1]['checked'], 0)
                self.assertEqual(result[spec.key]['count'], 0)
                cancel = Event()
                def stop(value):
                    if value.get('checked', 0) > 0:
                        cancel.set()
                ticks = iter(i * 0.05 for i in range(10000))
                with patch('modules.cleanup_services.engine.SPECS', (spec,)), patch('modules.cleanup_services.engine.time.monotonic', side_effect=lambda: next(ticks)):
                    with self.assertRaises(Cancelled):
                        engine.scan(cancel, stop)
                self.assertFalse(engine.complete)
            finally:
                engine.close()

    def test_protected_prefix_does_not_hide_similarly_named_siblings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for folder in ('keep', 'keep-other'):
                (root / folder).mkdir()
                (root / folder / 'cache.tmp').write_bytes(b'fixture')
            protected = [str(root / 'keep').upper()]
            seen = []
            files = list(walk_files(str(root), True, ('*.TMP',), protected, Event(), time.monotonic()+10,
                                    lambda exc: self.fail(str(exc)), on_visit=lambda folder, count: seen.append((folder,count))))
            self.assertEqual([Path(path).parent.name for path, info in files], ['keep-other'])
            self.assertTrue(seen)

    def test_progress_signals_are_bounded_even_for_many_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for i in range(500):
                (root / (str(i) + '.txt')).write_bytes(b'fixture')
            spec = replace(SPECS[0], age_days=0)
            engine = CleanupEngine({spec.key: (FileRule(str(root), ('*.tmp',), True),)}, {}, selected_keys=[spec.key])
            reports = []
            try:
                with patch('modules.cleanup_services.engine.SPECS', (spec,)), patch('modules.cleanup_services.engine.time.monotonic', return_value=1):
                    engine.scan(Event(), reports.append)
                self.assertEqual(len([r for r in reports if r.get('folder')]), 1)
            finally:
                engine.close()

if __name__ == '__main__':
    unittest.main()
