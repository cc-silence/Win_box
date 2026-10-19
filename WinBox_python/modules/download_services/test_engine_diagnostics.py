"""Regression coverage for engine output capture and exported task context."""
import configparser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock
import zipfile

from PySide6.QtCore import QCoreApplication
from .aria2_process import Aria2Process
from .aria2_rpc_client import Aria2RpcClient
from .engine_diagnostics import EngineDiagnostics
from ..main_pages.download.download_task_status import DownloadTaskStatusCoordinator
from ..log_services import export_logs


class DiagnosticsTests(unittest.TestCase):
    def test_resource_attempt_isolation_redaction_and_bounds(self):
        output = EngineDiagnostics()
        url = 'https://user:credential@example.test/a?signature=private'
        output.feed(('10/18 10:00:00 [ERROR] CUID#1 URI=' + url + '\n').encode())
        output.feed(b'Exception: HTTP status=503\n')
        output.feed(b'10/18 10:00:01 [ERROR] No URI available\n')
        self.assertIn('503', output.snapshot(url))
        self.assertNotIn('credential', output.snapshot(url))
        self.assertNotIn('private', output.snapshot(url))
        self.assertEqual(output.snapshot('https://example.test/other'), '')
        self.assertEqual(output.snapshot(url, time.monotonic() + 1), '')
        for i in range(100):
            output.feed(('10/18 10:00:01 [ERROR] URI=' + url + '\n').encode())
            output.feed(b'x' * 20000)
        self.assertLessEqual(len(output._blocks), output.MAX_BLOCKS)
        self.assertLessEqual(len(output.snapshot(url)), output.MAX_SNAPSHOT_CHARS)
        self.assertTrue(all(len(block[2]) <= output.MAX_BLOCK_CHARS for block in output._blocks))

    def test_failure_context_reaches_download_export(self):
        page = MagicMock()
        page.row_by_id = {'sid': {'node': {}}}
        entries = []
        page._append_info.side_effect = lambda text, level='info': entries.append((text, level))
        task = SimpleNamespace(software_id='sid', gid='0123456789abcdef', error_code='1',
                               completed_length=7, total_length=100,
                               engine_diagnostic='CUID#8 HTTP status=503', error_message='failure',
                               software_name='test', progress_percent=7.0, options={})
        operations = SimpleNamespace(_page=page, _try_next_network_channel=lambda *_: False)
        DownloadTaskStatusCoordinator(operations).on_task_failed(task)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'export.zip'
            export_logs(destination, 'download', entries)
            with zipfile.ZipFile(destination) as archive:
                text = archive.read('information.txt').decode('utf-8')
                self.assertIn('HTTP status=503', text)
                self.assertIn('0123456789abcdef', text)

    def test_real_engine_http_failure_and_reader_cleanup(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                self.send_response(503)
                self.send_header('Content-Length', '0')
                self.end_headers()
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with tempfile.TemporaryDirectory() as directory:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            config = configparser.ConfigParser()
            config.read_dict({'aria2_rpc': {'port': str(port), 'secret': 'test-only'},
                              'aria2': {'aria2_path': str(Path('bin/aria2/aria2c.exe').resolve()),
                                        'session_file': str(Path(directory) / 'session')},
                              'download': {'download_dir': directory}})
            manager = SimpleNamespace(load=lambda: config, resolve_path=lambda value: value,
                                      normalized_download_dir=lambda value: value,
                                      bool_value=lambda value: str(value).lower() == 'true')
            process = Aria2Process(manager)
            errors = []
            process.processCrashed.connect(errors.append)
            try:
                process.start()
                self.assertTrue(process.is_running, errors)
                reader = process._output_thread
                rpc = Aria2RpcClient(port=port, secret='test-only')
                url = f'http://127.0.0.1:{server.server_port}/failed?signature=private'
                started = time.monotonic()
                gid = rpc.add_uri(url, {'dir': directory, 'max-tries': '1', 'out': 'isolated.bin'})
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    status = rpc.tell_status(gid)
                    if status['status'] == 'error':
                        break
                    time.sleep(0.05)
                self.assertEqual(status['status'], 'error')
                # Wait for the independent pipe reader, never block the product UI.
                while time.monotonic() < deadline and '503' not in process.failure_details(url, started):
                    time.sleep(0.02)
                details = process.failure_details(url, started)
                self.assertIn('503', details)
                self.assertIn('CUID#', details)
                self.assertNotIn('private', details)
                self.assertEqual(process.failure_details(url + 'other', started), '')
            finally:
                process.stop()
                server.shutdown()
                server.server_close()
            self.assertFalse(reader.is_alive())
            self.assertFalse(process.is_running)


if __name__ == '__main__':
    unittest.main()
