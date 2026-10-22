"""公共 HTTP/SOCKS 转接的本机协议回归。"""
import os
import json
import hashlib
import ssl
import subprocess
import tempfile
import time
from pathlib import Path
from datetime import datetime, timedelta
import socket
import socketserver
import threading
import unittest
import urllib.request
from unittest.mock import patch
from http.server import ThreadingHTTPServer

from modules.http_socks_bridge import ProxyBridgePool
from modules.version_services import test_monthly_socks as fixtures


class ProxyBridgeTests(unittest.TestCase):
    """使用真实 urllib 穿过本机 SOCKS，不访问外网。"""
    def setUp(self):
        self.origin = ThreadingHTTPServer(('127.0.0.1', 0), fixtures.OriginHandler)
        self.socks = socketserver.ThreadingTCPServer(('127.0.0.1', 0), fixtures.SocksHandler)
        self.socks.daemon_threads = True
        self.socks.origin_port = self.origin.server_port
        self.socks.destinations = []
        for server in (self.origin, self.socks):
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
            thread.start()
            self.addCleanup(self.stop_server, server, thread)
        self.proxy_url = f'socks5h://127.0.0.1:{self.socks.server_address[1]}'

    @staticmethod
    def stop_server(server, thread):
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    def test_get_post_redirect_and_closed_port(self):
        with ProxyBridgePool() as pool, patch.dict(os.environ, {'NO_PROXY': '', 'no_proxy': ''}):
            endpoint = pool.http_proxy(self.proxy_url)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({'http': endpoint}))
            for path, body in (('/ok', None), ('/form', b'form=untouched'), ('/redirect', None)):
                request = urllib.request.Request(f'http://catalog.fixture.invalid:{self.origin.server_port}{path}', data=body)
                with opener.open(request, timeout=3) as response:
                    self.assertEqual(response.read(), body or b'fixture-page')
            self.assertEqual(pool.http_proxy(self.proxy_url), endpoint)
        from urllib.parse import urlsplit
        port = urlsplit(endpoint).port
        with socket.socket() as connection:
            self.assertNotEqual(connection.connect_ex(('127.0.0.1', port)), 0)
        self.assertEqual(len(self.socks.destinations), 4)

    def test_connect_tunnel(self):
        with ProxyBridgePool() as pool:
            from urllib.parse import urlsplit
            port = urlsplit(pool.http_proxy(self.proxy_url)).port
            with socket.create_connection(('127.0.0.1', port), timeout=3) as connection:
                connection.sendall(f'CONNECT catalog.fixture.invalid:{self.origin.server_port} HTTP/1.1\r\nHost: catalog.fixture.invalid\r\n\r\n'.encode())
                response = b''
                while b'\r\n\r\n' not in response:
                    response += connection.recv(1)
                self.assertIn(b'200 Connection established', response)
                connection.sendall(b'GET /ok HTTP/1.1\r\nHost: catalog.fixture.invalid\r\nConnection: close\r\n\r\n')
                data = b''
                while True:
                    block = connection.recv(65536)
                    if not block:
                        break
                    data += block
                self.assertIn(b'fixture-page', data)

    def test_http_and_direct_need_no_bridge(self):
        with ProxyBridgePool() as pool:
            self.assertEqual(pool.http_proxy('http://localhost:8580'), 'http://localhost:8580')
            self.assertEqual(pool.http_proxy(''), '')
            self.assertFalse(pool._bridges)

    def test_script_runner_urllib_and_curl_with_http_fallback(self):
        from types import SimpleNamespace
        from modules.network_policy import NetworkChannel
        from modules.version_services.script_runner import ScriptRunner
        runner = ScriptRunner(config_manager=SimpleNamespace())
        channels = [NetworkChannel('http_proxy', 'HTTP', 'http://127.0.0.1:1'),
                    NetworkChannel('socks_proxy', 'SOCKS', self.proxy_url)]
        url = f'http://catalog.fixture.invalid:{self.origin.server_port}/ok'
        source = ("import urllib.request,json,subprocess,os\n"
                  "try:\n"
                  f" data=urllib.request.urlopen({url!r},timeout=3).read().decode()\n"
                  f" curl=subprocess.run([os.environ['WINBOX_CURL'],'--fail','--silent','--max-time','3',{url!r}],capture_output=True,timeout=4)\n"
                  " print(json.dumps({'success':curl.returncode==0,'data':data,'curl':curl.stdout.decode()}))\n"
                  "except Exception as error: print(json.dumps({'success':False,'error':str(error)}))\n")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'probe.py'
            script.write_text(source, encoding='utf-8')
            with patch('modules.version_services.script_runner.allowed_channels', return_value=channels), patch.object(runner, '_detect_system_proxy', return_value='none'):
                ok, output = runner._run_with_system_then_proxy(script, 'python', 10000, download_mode='proxy')
            self.assertTrue(ok, output)
            result = json.loads(output)
            self.assertEqual(result['data'], 'fixture-page')
            self.assertEqual(result['curl'], 'fixture-page')

    def test_real_aria2_download_via_socks_and_http(self):
        from types import SimpleNamespace
        from modules.download_services.aria2_task_commands import Aria2TaskCommandService
        from modules.download_services.aria2_rpc_client import Aria2RpcClient
        from modules.network_policy import NetworkChannel, env_for_channel
        from urllib.parse import urlsplit
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory, ProxyBridgePool() as outer:
            root_dir = Path(directory)
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
            process = subprocess.Popen(
                [str(root/'bin/aria2/aria2c.exe'), '--no-conf=true','--enable-rpc=true','--rpc-listen-all=false',
                 f'--rpc-listen-port={port}', '--rpc-secret=local-proxy-test', '--file-allocation=none',
                 '--split=1','--max-connection-per-server=1','--summary-interval=0','--console-log-level=warn'],
                cwd=root_dir, env=env_for_channel(NetworkChannel('direct','direct')),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            command = Aria2TaskCommandService(None, self.fail)
            rpc = Aria2RpcClient(port=port, secret='local-proxy-test')
            try:
                deadline = time.monotonic() + 8
                while True:
                    try:
                        rpc.get_version()
                        break
                    except ConnectionError:
                        if process.poll() is not None or time.monotonic() > deadline:
                            self.fail('Isolated aria2 did not start')
                        time.sleep(0.05)
                http_endpoint = outer.http_proxy(self.proxy_url)
                for name, proxy in (('socks',self.proxy_url), ('http',http_endpoint)):
                    options = {'http-proxy':proxy,'https-proxy':proxy,'proxy-method':'tunnel','max-tries':'1'}
                    task = SimpleNamespace(filename=name+'.bin',save_dir=root_dir,options=options,
                                           url=f'http://catalog.fixture.invalid:{self.origin.server_port}/ok')
                    gid = command.submit(rpc, task)
                    self.assertEqual(task.options['http-proxy'], proxy)
                    deadline = time.monotonic() + 8
                    while True:
                        state = rpc.tell_status(gid)
                        if state['status'] in ('complete','error'):
                            break
                        if time.monotonic() > deadline:
                            self.fail('Isolated aria2 download deadline exceeded')
                        time.sleep(0.05)
                    self.assertEqual(state['status'],'complete',state.get('errorMessage'))
                    self.assertEqual((root_dir/(name+'.bin')).read_bytes(), b'fixture-page')
            finally:
                try:
                    rpc.force_shutdown()
                except (ConnectionError, RuntimeError):
                    pass
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
                command.close_proxy_bridges()

    def test_https_tunnel_keeps_certificate_verification(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        from urllib.error import URLError
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'catalog.fixture.invalid')])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(datetime.utcnow()-timedelta(days=1))
                .not_valid_after(datetime.utcnow()+timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName('catalog.fixture.invalid')]),critical=False)
                .sign(key, hashes.SHA256()))
        with tempfile.TemporaryDirectory() as directory, ProxyBridgePool() as pool:
            directory = Path(directory)
            key_path = directory/'key.pem'
            cert_path = directory/'cert.pem'
            key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert_path, key_path)
            server = ThreadingHTTPServer(('127.0.0.1',0), fixtures.OriginHandler)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval':0.05},daemon=True)
            thread.start()
            try:
                self.socks.origin_port = server.server_port
                url = f'https://catalog.fixture.invalid:{server.server_port}/ok'
                endpoint = pool.http_proxy(self.proxy_url)
                for trusted in (True, False):
                    client_context = ssl.create_default_context(cafile=str(cert_path)) if trusted else ssl.create_default_context()
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({'https':endpoint}), urllib.request.HTTPSHandler(context=client_context))
                    with patch.dict(os.environ, {'NO_PROXY':'','no_proxy':''}):
                        if trusted:
                            with opener.open(url,timeout=3) as response:
                                self.assertEqual(response.read(), b'fixture-page')
                        else:
                            with self.assertRaises(URLError) as error:
                                opener.open(url,timeout=3)
                            self.assertIn('CERTIFICATE_VERIFY_FAILED',str(error.exception))
            finally:
                self.stop_server(server, thread)


if __name__ == '__main__':
    unittest.main()
