"""\u66f4\u65b0\u8bca\u65ad\u7684\u8131\u654f\u3001\u6709\u754c\u548c\u540e\u53f0\u5bfc\u51fa\u56de\u5f52\u3002"""
import json,tempfile,threading,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from modules.app_update_services import diagnostics as d
from modules.app_update_services.diagnostics_export import export_update_logs
from modules.error_logs import ErrorLogStore

class DiagnosticTests(unittest.TestCase):
    def test_export_contains_persisted_failure_and_excludes_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store=ErrorLogStore(root/'errors')
            d.record('test_download',stage='download',password='private-value',proxy_url='http://user:private-value@example.com')
            store.append(d.MARKER+json.dumps({'event':'install_failed','stage':'validating'}))
            with patch('modules.error_log_hooks.current_error_logs',return_value=store):
                export_update_logs(root/'update.zip',d.snapshot(),app_version='2.1.10_alpha')
            with zipfile.ZipFile(root/'update.zip') as archive:
                self.assertIsNone(archive.testzip())
                data=b'\n'.join(archive.read(name) for name in archive.namelist())
            self.assertIn(b'test_download',data);self.assertIn(b'install_failed',data)
            self.assertNotIn(b'private-value',data)

    def test_record_limit_and_cancelled_export(self):
        for index in range(300):d.record('bounded_test',received=index)
        self.assertLessEqual(len(d.snapshot()),257)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store=ErrorLogStore(root/'errors');cancel=threading.Event();cancel.set()
            with patch('modules.error_log_hooks.current_error_logs',return_value=store):
                with self.assertRaises(InterruptedError):export_update_logs(root/'cancelled.zip',d.snapshot(),cancel=cancel)
            self.assertFalse((root/'cancelled.zip').exists())
