"""\u7f51\u7edc\u8bca\u65ad\u79bb\u7ebf\u56de\u5f52\u3002"""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from modules import network_diagnostics as diag

class NetworkDiagnosticTests(unittest.TestCase):
    def setUp(self):
        with diag._LOCK:
            diag._EVENTS.clear()
            diag._PROBES.clear()

    def test_bounded_snapshot_and_credentials(self):
        channel = SimpleNamespace(name='http_proxy', proxy_url='http://user:secret@127.0.0.1:1081/path?token=hidden')
        row = dict(index=25, status=1, gateways=['192.168.11.1'], ipv4_metric=25)
        with patch('modules.platform_services.network_inventory.adapter_snapshot', return_value=[row]):
            diag.capture_attempt(channel, 'fixture.py', 'abc')
        event = diag.recent_network_events()[0]
        self.assertEqual(event['attempt_id'], 'abc')
        self.assertEqual(event['adapters'][0]['gateways'], ['192.168.11.1'])
        for secret in ('secret', 'user', 'hidden', 'token'):
            self.assertNotIn(secret, json.dumps(event))
        event['adapters'].clear()
        self.assertTrue(diag.recent_network_events()[0]['adapters'])
        for i in range(100):
            diag.record_event('fixture', number=i)
        self.assertEqual(len(diag.recent_network_events()), 64)

    def test_tcp_refused_and_throttled(self):
        with patch.object(diag.socket, 'create_connection', side_effect=ConnectionRefusedError(10061, 'refused')) as connect:
            diag.probe_failed_proxy('http://127.0.0.1:1081')
            diag.probe_failed_proxy('http://127.0.0.1:1081')
        self.assertEqual(connect.call_count, 1)
        event = diag.recent_network_events()[-1]
        self.assertEqual(event['stage'], 'proxy_tcp')
        self.assertEqual(event['error_code'], 10061)
        self.assertTrue(event['synthetic'])

    def _http_reply(self, reply):
        connection = MagicMock()
        connection.getsockname.return_value = ('127.0.0.1', 123)
        connection.recv.side_effect = [bytes([b]) for b in reply]
        return connection

    def test_connect_rejected_without_tls(self):
        connection = self._http_reply(b'HTTP/1.1 502 Bad Gateway\r\n\r\n')
        with patch.object(diag.socket, 'create_connection', return_value=connection), patch.object(diag.ssl, 'create_default_context') as context:
            diag.probe_failed_proxy('http://127.0.0.1:1081')
        self.assertFalse(context.called)
        event = diag.recent_network_events()[-1]
        self.assertEqual(event['http_status'], 502)
        self.assertEqual(event['stage'], 'http_connect')
        connection.close.assert_called_once()

    def test_tls_failure_is_distinct(self):
        connection = self._http_reply(b'HTTP/1.1 200 OK\r\n\r\n')
        with patch.object(diag.socket, 'create_connection', return_value=connection), patch.object(diag.ssl, 'create_default_context') as context:
            context.return_value.wrap_socket.side_effect = diag.ssl.SSLEOFError(8, 'EOF')
            diag.probe_failed_proxy('http://127.0.0.1:1081')
        event = diag.recent_network_events()[-1]
        self.assertEqual(event['stage'], 'target_tls')
        self.assertEqual(event['error'], 'SSLEOFError')
        connection.close.assert_called_once()

    def test_socks_delegates_dns_and_closes_tls(self):
        connection = MagicMock()
        with patch('modules.socks_transport.connect_via_socks', return_value=connection) as connect, patch.object(diag.ssl, 'create_default_context') as context:
            secured = context.return_value.wrap_socket.return_value
            diag.probe_failed_proxy('socks5h://127.0.0.1:1080')
        self.assertEqual(connect.call_args.args, ('socks5h://127.0.0.1:1080', diag.PROBE_TARGET, 443))
        self.assertEqual(diag.recent_network_events()[-1]['outcome'], 'tls_connected')
        secured.close.assert_called_once()

    def test_named_proxy_does_not_start_unbounded_dns(self):
        with patch.object(diag.socket, 'create_connection') as connect:
            diag.probe_failed_proxy('http://proxy.invalid:1081')
        connect.assert_not_called()
        self.assertEqual(diag.recent_network_events()[-1]['reason'], 'non_numeric_proxy_host')

    def test_export_contains_events(self):
        from modules.log_services import export_logs
        diag.record_event('fixture', stage='target_tls')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'feedback.zip'
            with patch('modules.platform_services.network_inventory.network_snapshot', return_value={'schema_version': 1}), patch('modules.direct_transport.recent_direct_events', return_value=[]):
                export_logs(path, 'download', [])
            with zipfile.ZipFile(path) as archive:
                data = json.loads(archive.read('network-info.json'))
            self.assertEqual(data['proxy_events'][-1]['stage'], 'target_tls')


    def test_malformed_proxy_reply_is_diagnostic_failure(self):
        connection = self._http_reply(b'broken\r\n\r\n')
        with patch.object(diag.socket, 'create_connection', return_value=connection):
            diag.probe_failed_proxy('http://127.0.0.1:1081')
        self.assertEqual(diag.recent_network_events()[-1]['error'], 'ValueError')
        connection.close.assert_called_once()

    def test_deadline_prevents_late_connection(self):
        with patch.object(diag.time, 'monotonic', side_effect=[0, 3, 3]), patch.object(diag.socket, 'create_connection') as connect:
            diag.probe_failed_proxy('http://127.0.0.1:1081')
        connect.assert_not_called()
        self.assertEqual(diag.recent_network_events()[-1]['error'], 'TimeoutError')

    def test_real_relay_records_counts_without_payload(self):
        import socket
        import threading
        from modules.http_socks_bridge import _relay
        left, client = socket.socketpair()
        right, upstream = socket.socketpair()
        try:
            client.sendall(b'private-request')
            client.shutdown(socket.SHUT_WR)
            upstream.sendall(b'private-response')
            upstream.shutdown(socket.SHUT_WR)
            stats = {}
            _relay(left, right, threading.Event(), stats)
            self.assertEqual(stats['client_bytes'], len(b'private-request'))
            self.assertEqual(stats['upstream_bytes'], len(b'private-response'))
            self.assertNotIn('private', json.dumps(stats))
        finally:
            for connection in (left, client, right, upstream):
                connection.close()

if __name__ == '__main__':
    unittest.main()
