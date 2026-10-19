"""月度更新 SOCKS 检测的离线协议回归，只连接本机测试服务。"""
import importlib.util
import os
from pathlib import Path
import select
import socket
import socketserver
import struct
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch
import urllib.request

from modules.network_policy import _parse_proxy_server, env_for_channel, NetworkChannel, CHANNEL_SYSTEM_PROXY, CHANNEL_DIRECT

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = next((ROOT / 'user_scripts/download_link/python').glob('*Windows*.py'))
spec = importlib.util.spec_from_file_location('monthly_socks_fixture', SCRIPT)
monthly = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monthly)


def receive_exact(connection, count):
    """按 SOCKS 报文长度读取，提前断开则失败。"""
    result = b''
    while len(result) < count:
        part = connection.recv(count - len(result))
        if not part:
            raise EOFError('SOCKS peer closed')
        result += part
    return result


class OriginHandler(BaseHTTPRequestHandler):
    """提供本机 GET/POST、跳转和 HTTP 错误样本。"""
    def do_GET(self):
        if self.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', '/ok')
            self.end_headers()
            return
        body = b'fixture-page'
        self.send_response(403 if self.path == '/blocked' else 200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class SocksHandler(socketserver.BaseRequestHandler):
    """校验 SOCKS5 握手与远程域名，仅转发到本机测试端口。"""
    def handle(self):
        self.request.settimeout(3)
        version, count = receive_exact(self.request, 2)
        assert version == 5
        assert 0 in receive_exact(self.request, count)
        self.request.sendall(b'\x05\x00')
        version, command, reserved, kind = receive_exact(self.request, 4)
        assert (version, command, reserved, kind) == (5, 1, 0, 3)
        host = receive_exact(self.request, receive_exact(self.request, 1)[0]).decode('ascii')
        port = struct.unpack('!H', receive_exact(self.request, 2))[0]
        self.server.destinations.append((host, port))
        assert host == 'catalog.fixture.invalid'
        assert port == self.server.origin_port
        with socket.create_connection(('127.0.0.1', port), timeout=3) as upstream:
            self.request.sendall(b'\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00')
            while True:
                ready, _, _ = select.select([self.request, upstream], [], [], 3)
                if not ready:
                    return
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    (upstream if source is self.request else self.request).sendall(data)


class MonthlySocksTests(unittest.TestCase):
    """用真实内置 curl 验证 SOCKS 传输，不访问外网。"""
    @classmethod
    def setUpClass(cls):
        cls.origin = ThreadingHTTPServer(('127.0.0.1', 0), OriginHandler)
        cls.socks = socketserver.ThreadingTCPServer(('127.0.0.1', 0), SocksHandler)
        cls.socks.daemon_threads = True
        cls.socks.origin_port = cls.origin.server_port
        cls.socks.destinations = []
        cls.threads = []
        for server in (cls.origin, cls.socks):
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
            thread.start()
            cls.threads.append(thread)

    @classmethod
    def tearDownClass(cls):
        for server in (cls.origin, cls.socks):
            server.shutdown()
            server.server_close()
        for thread in cls.threads:
            thread.join(timeout=3)

    def proxy_env(self):
        return {
            'HTTP_PROXY': f'socks5h://127.0.0.1:{self.socks.server_address[1]}',
            'HTTPS_PROXY': f'socks5h://127.0.0.1:{self.socks.server_address[1]}',
            'WINBOX_CURL': str(ROOT / 'bin/curl/curl.exe'),
            'SYSTEMROOT': os.environ.get('SYSTEMROOT', r'C:\Windows'),
        }

    def request(self, path, data=None):
        return urllib.request.Request(f'http://catalog.fixture.invalid:{self.origin.server_port}{path}', data=data)

    def test_system_mapping_and_http_priority(self):
        self.assertEqual(_parse_proxy_server('socks=127.0.0.1:9150'), 'socks5h://127.0.0.1:9150')
        self.assertEqual(_parse_proxy_server('socks=127.0.0.1:9150;https=127.0.0.1:8580'), 'http://127.0.0.1:8580')
        self.assertEqual(_parse_proxy_server('http://user:p%3Dword@localhost:8080'), 'http://user:p%3Dword@localhost:8080')
        self.assertEqual(_parse_proxy_server('ftp=localhost:21'), '')
        self.assertEqual(_parse_proxy_server('socks=socks4a://localhost:1080'), 'socks4a://localhost:1080')

    def test_real_socks_get_post_redirect(self):
        with patch.dict(os.environ, self.proxy_env(), clear=True):
            for path, body in (('/ok', None), ('/redirect', None), ('/form', b'updateIDs=[{"size":0}]')):
                with self.subTest(path=path):
                    response, insecure = monthly.urlopen_with_fallback(self.request(path, body), allow_failure=True)
                    with response:
                        self.assertEqual(response.read(), body or b'fixture-page')
                    self.assertFalse(insecure)
        self.assertTrue(self.socks.destinations)

    def test_http_error_does_not_fall_back_to_direct(self):
        with patch.dict(os.environ, self.proxy_env(), clear=True), patch.object(monthly.urllib.request, 'urlopen') as direct:
            with self.assertRaises(monthly.NetworkRequestError):
                monthly.urlopen_with_fallback(self.request('/blocked'), allow_failure=True)
            direct.assert_not_called()

    def test_direct_and_http_keep_urllib(self):
        for env in ({'NO_PROXY': '*'}, {'HTTP_PROXY': 'http://127.0.0.1:8580'}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), patch.object(monthly.urllib.request, 'urlopen', return_value='response') as urlopen:
                self.assertEqual(monthly.urlopen_with_fallback(self.request('/ok')), ('response', False))
                urlopen.assert_called_once()

    def test_timeout_closes_response(self):
        with patch.dict(os.environ, self.proxy_env(), clear=True), patch.object(monthly.subprocess, 'run', side_effect=subprocess.TimeoutExpired('curl', 12)) as run:
            with self.assertRaises(monthly.NetworkRequestError):
                monthly.urlopen_with_fallback(self.request('/ok'), allow_failure=True)
            self.assertTrue(run.call_args.kwargs['stdout'].closed)

    def test_channel_environment_and_direct_bypass(self):
        proxy = _parse_proxy_server('socks=127.0.0.1:9150')
        with patch.dict(os.environ, {'NO_PROXY': '*'}, clear=True):
            env = env_for_channel(NetworkChannel(CHANNEL_SYSTEM_PROXY, 'system', proxy))
        self.assertEqual(env['HTTPS_PROXY'], 'socks5h://127.0.0.1:9150')
        self.assertNotIn('NO_PROXY', env)
        with patch.dict(os.environ, env_for_channel(NetworkChannel(CHANNEL_DIRECT, 'direct')), clear=True):
            self.assertEqual(monthly.socks_proxy_for_request(self.request('/ok')), '')


if __name__ == '__main__':
    unittest.main()
