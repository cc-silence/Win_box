"""文件大小元数据定向回归；仅使用本机 HTTP 服务和模拟数据。"""
from copy import deepcopy
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread
import time
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from modules.network_policy import NetworkChannel, CHANNEL_DIRECT, env_for_channel
from modules.version_services.script_environment import inject_winbox_curl_env
from modules.version_services.script_runner import ScriptRunner
from modules.version_services.version_checker import VersionChecker
from modules.error_logs import ErrorLogStore, ErrorFileHandler
from modules.version_services import download_size as size


class SizeMetadataTests(unittest.TestCase):
    def test_declared_values_and_unknown_are_distinct(self):
        for value, expected in ((0, 0), ('0', 0), ('1048576', 1048576), (None, None), (True, None), (-1, None), ('12 MB', None)):
            self.assertEqual(size.declared_file_size({'size': value}), expected)

    def test_known_size_avoids_extra_request_and_does_not_mutate_result(self):
        original = {'success': True, 'download_url': 'https://example.invalid/a.exe', 'size_bytes': '1234'}
        with patch.object(size, '_probe_size') as probe:
            result = size.enrich_download_sizes(original, {})
        self.assertEqual(result['file_size'], 1234)
        self.assertNotIn('file_size', original)
        probe.assert_not_called()

    def test_multi_file_sizes_are_deduplicated_and_only_complete_sum_is_used(self):
        original = {'success': True, 'downloads': [{'url': 'a'}, {'url': 'a'}, {'url': 'b'}]}
        saved = deepcopy(original)
        with patch.object(size, '_probe_size', side_effect=lambda url, env: 1024 if url == 'a' else None) as probe:
            result = size.enrich_download_sizes(original, {})
        self.assertEqual(probe.call_count, 2)
        self.assertEqual(result['downloads'][1]['file_size'], 1024)
        self.assertNotIn('file_size', result)
        self.assertEqual(original, saved)
        with patch.object(size, '_probe_size', return_value=1024):
            result = size.enrich_download_sizes(original, {})
        self.assertEqual(result['file_size'], 3072)

    def test_multi_file_probe_count_is_bounded(self):
        data = {'success': True, 'downloads': [{'url': str(i)} for i in range(100)]}
        with patch.object(size, '_probe_size', return_value=None) as probe:
            result = size.enrich_download_sizes(data, {})
        self.assertEqual(probe.call_count, size.MAX_SIZE_PROBES)
        self.assertEqual(len(result['downloads']), 100)
        self.assertNotIn('file_size', result)

    def test_header_parsing_ignores_redirect_size_and_query_failures(self):
        for response, expected in (
            (b'HTTP/1.1 302 Found\r\nContent-Length: 999\r\n\r\nHTTP/2 200\r\nContent-Length: 2048\r\n\r\n', 2048),
            (b'HTTP/2 200\r\nContent-Length: 0\r\n', 0),
            (b'HTTP/2 403\r\nContent-Length: 999\r\n', None),
            (b'HTTP/2 200\r\nContent-Encoding: gzip\r\nContent-Length: 999\r\n', None),
            (b'HTTP/2 200\r\nTransfer-Encoding: chunked\r\n', None),
        ):
            with patch.object(size.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, response)) as run, patch.object(size._LOG, 'error'):
                self.assertEqual(size._probe_size('https://example.invalid/a', {'WINBOX_CURL': 'curl.exe'}), expected)
                self.assertIn('--head', run.call_args.args[0])
                self.assertIn('--max-time', run.call_args.args[0])
                self.assertEqual(run.call_args.kwargs['timeout'], size.PROCESS_TIMEOUT_SECONDS)
        with patch.object(size.subprocess, 'run', side_effect=subprocess.TimeoutExpired('curl', 3)), patch.object(size._LOG, 'error'):
            self.assertIsNone(size._probe_size('https://example.invalid/a', {'WINBOX_CURL': 'curl.exe'}))


class SizeRetryAndCacheTests(unittest.TestCase):
    def setUp(self):
        self.env = {'WINBOX_CURL': 'curl.exe', 'HTTPS_PROXY': 'http://proxy.fixture:1081'}
        self.url = 'https://user:password@example.invalid/file.msu?token=private-token'
        self.old_cache = VersionChecker._check_cache
        VersionChecker._check_cache = {}
        self.addCleanup(setattr, VersionChecker, '_check_cache', self.old_cache)

    def test_timeout_is_retried_once_on_the_same_channel_and_success_is_quiet(self):
        timeout = subprocess.CompletedProcess([], 28, b'', b'timed out')
        success = subprocess.CompletedProcess([], 0, b'HTTP/2 200\r\nContent-Length: 4096\r\n', b'')
        with patch.object(size.subprocess, 'run', side_effect=[timeout, success]) as run, patch.object(size._LOG, 'error') as log:
            self.assertEqual(size._probe_size(self.url, self.env), 4096)
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertIs(call.kwargs['env'], self.env)
            command = call.args[0]
            self.assertEqual(command[command.index('--connect-timeout')+1], '3')
            self.assertEqual(command[command.index('--max-time')+1], '4')
        log.assert_not_called()

    def test_repeated_timeout_is_bounded_and_logged_without_credentials(self):
        with patch.object(size.subprocess, 'run', side_effect=subprocess.TimeoutExpired('curl', 5)) as run, self.assertLogs('winbox.download_size', level='ERROR') as logs:
            self.assertIsNone(size._probe_size(self.url, self.env))
        self.assertEqual(run.call_count, 2)
        text = '\n'.join(logs.output)
        self.assertIn('file.msu', text)
        self.assertIn('2/2', text)
        self.assertNotIn('password', text)
        self.assertNotIn('private-token', text)
        self.assertNotIn('proxy.fixture', text)

    def test_final_failure_reaches_the_existing_error_log_file(self):
        response = subprocess.CompletedProcess([], 0, b'HTTP/2 404\r\nContent-Length: 999\r\n', b'')
        with tempfile.TemporaryDirectory() as directory:
            store = ErrorLogStore(directory=directory, version='test')
            handler = ErrorFileHandler(store)
            size._LOG.addHandler(handler)
            try:
                with patch.object(size.subprocess, 'run', return_value=response), patch.object(size._LOG, 'propagate', False):
                    self.assertIsNone(size._probe_size(self.url, self.env))
                text = store.error_path.read_text(encoding='utf-8')
                self.assertIn('HTTP 404', text)
                self.assertIn('file.msu', text)
                self.assertNotIn('password', text)
                self.assertNotIn('private-token', text)
            finally:
                size._LOG.removeHandler(handler)
                handler.close()

    def test_permanent_failures_do_not_retry(self):
        for response in (subprocess.CompletedProcess([], 0, b'HTTP/2 404\r\nContent-Length: 999\r\n', b''),
                         subprocess.CompletedProcess([], 0, b'HTTP/2 200\r\nTransfer-Encoding: chunked\r\n', b'')):
            with self.subTest(response=response), patch.object(size.subprocess, 'run', return_value=response) as run, self.assertLogs('winbox.download_size', level='ERROR'):
                self.assertIsNone(size._probe_size(self.url, self.env))
            self.assertEqual(run.call_count, 1)

    def test_certificate_error_recovers_with_a_trusted_bundle_without_disabling_verification(self):
        failure = subprocess.CompletedProcess([], 60, b'', b'certificate failure')
        success = subprocess.CompletedProcess([], 0, b'HTTP/2 200\r\nContent-Length: 4096\r\n', b'')
        with patch.object(size, '_trusted_ca_bundle', return_value='trusted-ca.pem'), patch.object(
            size.subprocess, 'run', side_effect=[failure, success]
        ) as run, patch.object(size._LOG, 'error') as log:
            self.assertEqual(size._probe_size(self.url, self.env), 4096)
        self.assertEqual(run.call_count, 2)
        first, second = (call.args[0] for call in run.call_args_list)
        self.assertNotIn('--cacert', first)
        self.assertEqual(second[second.index('--cacert')+1], 'trusted-ca.pem')
        for call in run.call_args_list:
            self.assertIs(call.kwargs['env'], self.env)
            self.assertNotIn('-k', call.args[0])
            self.assertNotIn('--insecure', call.args[0])
        log.assert_not_called()

    def test_untrusted_chain_remains_rejected_and_retry_count_is_bounded(self):
        failure = subprocess.CompletedProcess([], 60, b'', b'certificate failure')
        for bundle, expected in ((None, 1), ('trusted-ca.pem', 2)):
            with self.subTest(bundle=bundle), patch.object(size, '_trusted_ca_bundle', return_value=bundle), patch.object(
                size.subprocess, 'run', return_value=failure
            ) as run, self.assertLogs('winbox.download_size', level='ERROR'):
                self.assertIsNone(size._probe_size(self.url, self.env))
            self.assertEqual(run.call_count, expected)
            for call in run.call_args_list:
                self.assertNotIn('-k', call.args[0])
                self.assertNotIn('--insecure', call.args[0])

    def test_incomplete_success_is_usable_but_not_cached(self):
        checker = VersionChecker(config_manager=object())
        incomplete = {'success': True, 'download_url': self.url, 'latest_version': '1.0'}
        checker._set_cached_result('fixture', incomplete)
        self.assertIsNone(checker._get_cached_result('fixture'))
        self.assertTrue(incomplete['success'])
        self.assertEqual(incomplete['download_url'], self.url)
        checker._check_cache['fixture'] = {'timestamp': time.time(), 'result': incomplete}
        self.assertIsNone(checker._get_cached_result('fixture'))
        self.assertNotIn('fixture', checker._check_cache)

    def test_complete_zero_size_and_version_only_cache_are_retained(self):
        checker = VersionChecker(config_manager=object())
        for payload in ({'success': True, 'download_url': self.url, 'file_size': 0},
                        {'success': True, 'latest_version': '1.0'},
                        {'success': True, 'downloads': [{'url': self.url, 'file_size': 4096}]}):
            checker._set_cached_result('fixture', payload)
            self.assertEqual(checker._get_cached_result('fixture'), payload)
        checker._check_cache['fixture']['timestamp'] -= checker._CACHE_TTL + 1
        self.assertIsNone(checker._get_cached_result('fixture'))
        self.assertNotIn('fixture', checker._check_cache)

    def test_partial_multi_file_size_cannot_hide_behind_a_total(self):
        checker = VersionChecker(config_manager=object())
        payload = {'success': True, 'file_size': 4096, 'downloads': [
            {'url': 'https://example.invalid/a', 'file_size': 1024},
            {'url': 'https://example.invalid/b'}]}
        checker._set_cached_result('fixture', payload)
        self.assertIsNone(checker._get_cached_result('fixture'))

    def test_temporary_http_failure_can_recover_without_losing_metadata(self):
        failure = subprocess.CompletedProcess([], 0, b'HTTP/2 503\r\nContent-Length: 999\r\n', b'')
        success = subprocess.CompletedProcess([], 0, b'HTTP/2 200\r\nContent-Length: 8192\r\n', b'')
        with patch.object(size.subprocess, 'run', side_effect=[failure, success]), patch.object(size._LOG, 'error') as log:
            result = size.enrich_download_sizes({'success': True, 'version': '1.0', 'url': self.url}, self.env)
        self.assertEqual(result['file_size'], 8192)
        self.assertEqual(result['version'], '1.0')
        log.assert_not_called()


class NativeSizeProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests = []
        owner = cls
        class Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                owner.requests.append(('HEAD', self.path))
                if self.path == '/slow':
                    time.sleep(2.25)
                if self.path == '/redirect':
                    self.send_response(302)
                    self.send_header('Location', '/file')
                    self.send_header('Content-Length', '999')
                else:
                    self.send_response(200)
                    self.send_header('Content-Length', '2097152')
                self.end_headers()
            def do_GET(self):
                owner.requests.append(('GET', self.path))
                self.send_response(500)
                self.end_headers()
            def log_message(self, *args):
                pass
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_real_curl_uses_head_through_redirect_without_downloading(self):
        env = inject_winbox_curl_env(env_for_channel(NetworkChannel(CHANNEL_DIRECT, 'fixture')))
        self.assertEqual(size._probe_size(self.url + '/redirect', env), 2097152)
        self.assertIn(('HEAD', '/redirect'), self.requests)
        self.assertIn(('HEAD', '/file'), self.requests)
        self.assertFalse(any(method == 'GET' for method, _ in self.requests))

    def test_real_tls_still_rejects_unknown_ca_and_wrong_hostname(self):
        import ssl
        from datetime import datetime, timedelta
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.x509.oid import NameOID
        except ImportError:
            self.skipTest('cryptography unavailable for local TLS fixture')
        now = datetime.utcnow()
        root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'WinBox local test CA')])
        root = (x509.CertificateBuilder().subject_name(root_name).issuer_name(root_name)
                .public_key(root_key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(days=1)).not_valid_after(now+timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .sign(root_key, hashes.SHA256()))
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
        leaf = (x509.CertificateBuilder().subject_name(name).issuer_name(root_name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(days=1)).not_valid_after(now+timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]), critical=False)
                .sign(root_key, hashes.SHA256()))
        class Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(200)
                self.send_header('Content-Length', '2048')
                self.end_headers()
            def log_message(self, *args):
                pass
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            ca = directory / 'ca.pem'
            cert = directory / 'server.pem'
            key_path = directory / 'server-key.pem'
            ca.write_bytes(root.public_bytes(serialization.Encoding.PEM))
            cert.write_bytes(leaf.public_bytes(serialization.Encoding.PEM)+ca.read_bytes())
            key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(str(cert), str(key_path))
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            env = inject_winbox_curl_env(env_for_channel(NetworkChannel(CHANNEL_DIRECT, 'TLS fixture')))
            try:
                with patch.object(size, '_trusted_ca_bundle', return_value=None), self.assertLogs('winbox.download_size', level='ERROR'):
                    self.assertIsNone(size._probe_size(f'https://localhost:{server.server_port}/file', env))
                with patch.object(size, '_trusted_ca_bundle', return_value=str(ca)):
                    self.assertEqual(size._probe_size(f'https://localhost:{server.server_port}/file', env), 2048)
                with patch.object(size, '_trusted_ca_bundle', return_value=str(ca)), self.assertLogs('winbox.download_size', level='ERROR'):
                    self.assertIsNone(size._probe_size(f'https://127.0.0.1:{server.server_port}/file', env))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_real_response_slower_than_old_two_second_limit_is_read(self):
        env = inject_winbox_curl_env(env_for_channel(NetworkChannel(CHANNEL_DIRECT, 'fixture')))
        result = size.enrich_download_sizes({'success': True, 'version': '1.0', 'url': self.url + '/slow'}, env)
        self.assertEqual(result['file_size'], 2097152)
        self.assertEqual(result['version'], '1.0')

    def test_sync_and_async_script_runner_keep_size_on_the_successful_channel(self):
        runner = ScriptRunner(config_manager=object())
        script_output = json.dumps({'success': True, 'version': '1.0', 'url': self.url + '/file'})
        received = []
        runner.scriptFinished.connect(lambda path, result: received.append(result))
        with patch('modules.version_services.script_runner.allowed_channels', return_value=[NetworkChannel(CHANNEL_DIRECT, 'fixture')]), patch.object(
            runner, '_run_script_process', return_value=(True, script_output)
        ), patch.object(runner, '_detect_system_proxy', return_value=''):
            result = runner.run_script('fixture.py', 'python')
            self.assertEqual(result['file_size'], 2097152)
            runner._run_python_async_worker(Path('fixture.py'))
        self.assertEqual(len(received), 2)
        self.assertTrue(all(result['file_size'] == 2097152 for result in received))

    def test_proxy_metadata_query_never_falls_back_to_direct(self):
        env = inject_winbox_curl_env(env_for_channel(NetworkChannel('http_proxy', 'fixture proxy', self.url)))
        self.assertEqual(size._probe_size('http://example.invalid/file', env), 2097152)
        self.assertIn(('HEAD', 'http://example.invalid/file'), self.requests)


if __name__ == '__main__':
    unittest.main()
