"""多网卡直连、网络快照和三条联网线路的定向回归。"""
from contextlib import ExitStack
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import urllib.request
import zipfile

from modules import direct_transport as direct
from modules.http_socks_bridge import ProxyBridgePool
from modules.network_policy import CHANNEL_DIRECT, NetworkChannel, env_for_channel
from modules.platform_services import network_inventory as inventory


class _DeniedSocket:
    def setblocking(self, value):
        pass
    def connect_ex(self, address):
        return errno.ENETUNREACH
    def close(self):
        pass


class _Owner:
    def __init__(self):
        self.stopped = threading.Event()
        self.connections = set()
    def track(self, connection):
        if self.stopped.is_set():
            raise OSError('stopped')
        self.connections.add(connection)
    def untrack(self, connection):
        self.connections.discard(connection)


class _Origin(BaseHTTPRequestHandler):
    content = b'0123456789abcdefghijklmnopqrstuvwxyz'
    def log_message(self, *args):
        pass
    def do_HEAD(self):
        self.send_response(200)
        self.send_header('Content-Length', str(len(self.content)))
        self.end_headers()
    def do_GET(self):
        if self.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', '/file')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        data = self.content
        if self.headers.get('Range') == 'bytes=4-9':
            data = data[4:10]
            self.send_response(206)
            self.send_header('Content-Range', f'bytes 4-9/{len(self.content)}')
        else:
            self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_POST(self):
        self.server.posts += 1
        data = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class DirectTransportTests(unittest.TestCase):
    def setUp(self):
        self.origin = ThreadingHTTPServer(('127.0.0.1', 0), _Origin)
        self.origin.posts = 0
        self.thread = threading.Thread(target=self.origin.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_origin)
        self.loopback = next((r['index'] for r in inventory.adapter_snapshot() if r['kind'] == 24), 1)
        self.real_socket = socket.socket

    def close_origin(self):
        self.origin.shutdown()
        self.origin.server_close()
        self.thread.join(timeout=2)

    def fallback(self):
        """模拟系统出口失败、备用网卡一失败、网卡二成功，真实连接本机服务。"""
        stack = ExitStack()
        self.addCleanup(stack.close)
        calls = []
        def create(family, kind):
            calls.append(family)
            return _DeniedSocket() if len(calls) % 3 == 1 else self.real_socket(family, kind)
        real_bind = inventory.bind_interface
        def bind(connection, family, index):
            if index == 99999:
                raise OSError(errno.ENETUNREACH, 'unreachable fixture interface')
            real_bind(connection, family, index)
        stack.enter_context(patch.object(direct, '_new_socket', side_effect=create))
        stack.enter_context(patch.object(direct, 'bind_interface', side_effect=bind))
        stack.enter_context(patch.object(direct, 'direct_interfaces',
                                        return_value=[(socket.AF_INET, 99999, 0), (socket.AF_INET, self.loopback, 1)]))
        stack.enter_context(patch.object(direct, 'adapter_snapshot', return_value=[]))
        stack.enter_context(patch.object(direct, '_resolve', side_effect=lambda host, port, deadline, stopped:
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('127.0.0.1', port))]))
        stack.enter_context(patch.object(inventory, 'adapter_snapshot', return_value=[]))
        stack.enter_context(patch.object(inventory, 'direct_interfaces',
                                        return_value=[(socket.AF_INET, 99, 0), (socket.AF_INET, self.loopback, 1)]))
        return calls

    def test_default_success_never_enumerates_fallback_interfaces(self):
        owner = _Owner()
        with patch.object(direct, 'adapter_snapshot') as snapshot:
            connection = direct.DirectConnector()('127.0.0.1', self.origin.server_port, owner)
        try:
            self.assertEqual(connection.getpeername()[1], self.origin.server_port)
            snapshot.assert_not_called()
        finally:
            owner.untrack(connection)
            connection.close()
        self.assertFalse(owner.connections)

    def test_bad_default_and_first_interface_recover_on_second_and_release_losers(self):
        self.fallback()
        owner = _Owner()
        connection = direct.DirectConnector()('fixture.invalid', self.origin.server_port, owner)
        self.assertEqual(owner.connections, {connection})
        connection.close()
        owner.untrack(connection)
        event = direct.recent_direct_events()[-1]
        self.assertEqual(event['outcome'], 'fallback_connected')
        self.assertEqual(event['interface_index'], self.loopback)
        self.assertEqual(len(event['attempts']), 3)
        self.assertFalse(owner.connections)

    def test_all_failed_and_cancel_are_bounded_and_close_connections(self):
        owner = _Owner()
        with patch.object(direct, '_new_socket', side_effect=lambda *args: _DeniedSocket()), \
             patch.object(direct, 'adapter_snapshot', return_value=[]):
            start = time.monotonic()
            with self.assertRaises(OSError):
                direct.DirectConnector()('127.0.0.1', self.origin.server_port, owner)
            self.assertLess(time.monotonic()-start, .5)
        self.assertFalse(owner.connections)
        owner.stopped.set()
        with self.assertRaises(OSError):
            direct.DirectConnector()('127.0.0.1', self.origin.server_port, owner)
        self.assertFalse(owner.connections)

    def test_dns_timeout_does_not_hold_the_request(self):
        gate = threading.Event()
        try:
            with patch.object(socket, 'getaddrinfo', side_effect=lambda *args, **kwargs: (gate.wait(2), [])[1]):
                start = time.monotonic()
                with self.assertRaises(TimeoutError):
                    direct._resolve('fixture.invalid', 80, start+.08, threading.Event())
                self.assertLess(time.monotonic()-start, .4)
        finally:
            gate.set()

    def test_http_redirect_range_post_and_proxy_close(self):
        self.fallback()
        with ProxyBridgePool() as pool, patch.dict(os.environ, {'NO_PROXY': '', 'no_proxy': ''}):
            endpoint = pool.direct_proxy()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({'http': endpoint}))
            base = f'http://fixture.invalid:{self.origin.server_port}'
            with opener.open(base+'/redirect', timeout=3) as response:
                self.assertEqual(response.read(), _Origin.content)
            request = urllib.request.Request(base+'/file', headers={'Range': 'bytes=4-9'})
            with opener.open(request, timeout=3) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.read(), _Origin.content[4:10])
            with opener.open(base+'/form', data=b'one-post', timeout=3) as response:
                self.assertEqual(response.read(), b'one-post')
            self.assertEqual(self.origin.posts, 1)
        from urllib.parse import urlsplit
        with self.real_socket() as connection:
            connection.settimeout(1)
            self.assertNotEqual(connection.connect_ex(('127.0.0.1', urlsplit(endpoint).port)), 0)

    def test_script_urllib_curl_and_size_share_the_same_fallback(self):
        self.fallback()
        from modules.version_services.script_runner import ScriptRunner
        channel = NetworkChannel(CHANNEL_DIRECT, 'direct')
        runner = ScriptRunner(config_manager=SimpleNamespace())
        url = f'http://fixture.invalid:{self.origin.server_port}/file'
        source = ("import json,urllib.request,subprocess,os\n"
                  f"url={url!r}\n"
                  "data=urllib.request.urlopen(url,timeout=3).read().decode()\n"
                  "curl=subprocess.run([os.environ['WINBOX_CURL'],'--fail','--silent','--max-time','3',url],capture_output=True,timeout=4)\n"
                  "print(json.dumps({'success':curl.returncode==0,'url':url,'data':data,'curl':curl.stdout.decode()}))\n")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/'probe.py'
            script.write_text(source, encoding='utf-8')
            with patch('modules.version_services.script_runner.allowed_channels', return_value=[channel]):
                ok, output = runner._run_with_system_then_proxy(script, 'python', 10000)
        self.assertTrue(ok, output)
        result = json.loads(output)
        self.assertEqual(result['data'].encode(), _Origin.content)
        self.assertEqual(result['curl'].encode(), _Origin.content)
        self.assertEqual(result['file_size'], len(_Origin.content))

    def test_real_aria2_download_uses_same_direct_fallback(self):
        self.fallback()
        from modules.download_services.aria2_task_commands import Aria2TaskCommandService
        from modules.download_services.aria2_rpc_client import Aria2RpcClient
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            with self.real_socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
            process = subprocess.Popen(
                [str(root/'bin/aria2/aria2c.exe'), '--no-conf=true', '--enable-rpc=true',
                 '--rpc-listen-all=false', f'--rpc-listen-port={port}', '--rpc-secret=direct-test',
                 '--file-allocation=none', '--split=1', '--max-connection-per-server=1',
                 '--summary-interval=0', '--console-log-level=warn'],
                cwd=directory, env=env_for_channel(NetworkChannel(CHANNEL_DIRECT, 'direct')),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            command = Aria2TaskCommandService(None, self.fail)
            rpc = Aria2RpcClient(port=port, secret='direct-test')
            try:
                deadline = time.monotonic()+6
                while True:
                    try:
                        rpc.get_version()
                        break
                    except ConnectionError:
                        if process.poll() is not None or time.monotonic() >= deadline:
                            self.fail('Isolated aria2 did not become ready')
                        time.sleep(.03)
                task = SimpleNamespace(filename='direct.bin', save_dir=directory,
                                       options={'winbox-network-channel': CHANNEL_DIRECT, 'max-tries': '1'},
                                       url=f'http://fixture.invalid:{self.origin.server_port}/file')
                gid = command.submit(rpc, task)
                deadline = time.monotonic()+6
                while True:
                    state = rpc.tell_status(gid)
                    if state['status'] in ('complete', 'error'):
                        break
                    if time.monotonic() >= deadline:
                        self.fail('Direct download timed out')
                    time.sleep(.03)
                self.assertEqual(state['status'], 'complete', state.get('errorMessage'))
                self.assertEqual((Path(directory)/'direct.bin').read_bytes(), _Origin.content)
                self.assertEqual(task.options, {'winbox-network-channel': CHANNEL_DIRECT, 'max-tries': '1'})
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



    def test_https_fallback_preserves_trust_and_hostname_verification(self):
        self.fallback()
        import ssl
        from datetime import datetime, timedelta
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        from urllib.error import URLError
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'fixture.invalid')])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(datetime.utcnow()-timedelta(days=1))
                .not_valid_after(datetime.utcnow()+timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName('fixture.invalid')]), critical=False)
                .sign(key, hashes.SHA256()))
        with tempfile.TemporaryDirectory() as directory, ProxyBridgePool() as pool:
            cert_path, key_path = Path(directory)/'cert.pem', Path(directory)/'key.pem'
            cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()))
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert_path, key_path)
            server = ThreadingHTTPServer(('127.0.0.1', 0), _Origin)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
            thread.start()
            try:
                endpoint = pool.direct_proxy()
                for trusted, host in ((True, 'fixture.invalid'), (False, 'fixture.invalid'), (True, 'mismatch.invalid')):
                    client = ssl.create_default_context(cafile=str(cert_path)) if trusted else ssl.create_default_context()
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({'https': endpoint}),
                                                         urllib.request.HTTPSHandler(context=client))
                    with patch.dict(os.environ, {'NO_PROXY': '', 'no_proxy': ''}):
                        if trusted and host == 'fixture.invalid':
                            with opener.open(f'https://{host}:{server.server_port}/file', timeout=3) as response:
                                self.assertEqual(response.read(), _Origin.content)
                        else:
                            with self.assertRaises(URLError) as error:
                                opener.open(f'https://{host}:{server.server_port}/file', timeout=3)
                            self.assertIn('CERTIFICATE_VERIFY_FAILED', str(error.exception))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_pending_connect_timeout_and_owner_shutdown_release_all_sockets(self):
        owner = _Owner()
        selector = Mock()
        class Pending(_DeniedSocket):
            def connect_ex(self, address):
                return errno.EWOULDBLOCK
        with patch.object(direct, '_new_socket', side_effect=lambda *args: Pending()), \
             patch.object(direct, 'adapter_snapshot', return_value=[]), \
             patch.object(direct.selectors, 'DefaultSelector') as create, \
             patch.object(direct, 'CONNECT_BUDGET', .12):
            create.return_value.__enter__.return_value = selector
            selector.select.side_effect = lambda timeout: (time.sleep(min(timeout, .01)) or [])
            start = time.monotonic()
            with self.assertRaises(OSError):
                direct.DirectConnector()('127.0.0.1', self.origin.server_port, owner)
            self.assertLess(time.monotonic()-start, .5)
            self.assertFalse(owner.connections)
            selector.select.side_effect = lambda timeout: (owner.stopped.set() or [])
            with self.assertRaises(OSError):
                direct.DirectConnector()('127.0.0.1', self.origin.server_port, owner)
            self.assertFalse(owner.connections)




    def test_same_host_dns_is_coalesced_and_failed_dns_is_not_cached(self):
        gate, started = threading.Event(), threading.Event()
        key = ('coalesce.fixture.invalid', 8888)
        record = (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('127.0.0.1', 8888))
        def lookup(*args, **kwargs):
            started.set()
            gate.wait(1)
            return [record]
        results = []
        with patch.object(socket, 'getaddrinfo', side_effect=lookup) as query:
            threads = [threading.Thread(target=lambda: results.append(
                direct._resolve(key[0], key[1], time.monotonic()+2, threading.Event()))) for _ in range(4)]
            try:
                for thread in threads:
                    thread.start()
                self.assertTrue(started.wait(1))
                gate.set()
                for thread in threads:
                    thread.join(timeout=2)
                self.assertEqual(results, [[record]]*4)
                query.assert_called_once()
                self.assertEqual(direct._resolve(*key, time.monotonic()+1, threading.Event()), [record])
                query.assert_called_once()
            finally:
                gate.set()
                with direct._DNS_LOCK:
                    direct._DNS_CACHE.pop(key, None)
        with patch.object(socket, 'getaddrinfo', side_effect=socket.gaierror('fixture error')) as query:
            for _ in range(2):
                with self.assertRaises(socket.gaierror):
                    direct._resolve('failed.fixture.invalid', 80, time.monotonic()+1, threading.Event())
            self.assertEqual(query.call_count, 2)

    def test_ipv6_answers_cannot_exclude_all_ipv4_candidates(self):
        owner = _Owner()
        records = [(socket.AF_INET6, socket.SOCK_STREAM, 0, '', (f'2001:db8::{i}', 80, 0, 0)) for i in range(1, 6)]
        records.append((socket.AF_INET, socket.SOCK_STREAM, 0, '', ('192.0.2.1', 80)))
        families = []
        def create(family, kind):
            families.append(family)
            return _DeniedSocket()
        with patch.object(direct, '_resolve', return_value=records), \
             patch.object(direct, '_new_socket', side_effect=create), \
             patch.object(direct, 'adapter_snapshot', return_value=[]):
            with self.assertRaises(OSError):
                direct.DirectConnector()('fixture.invalid', 80, owner)
        self.assertIn(socket.AF_INET, families)
        self.assertEqual(families.count(socket.AF_INET6), 2)
        self.assertFalse(owner.connections)



class InventoryTests(unittest.TestCase):
    def test_bind_uses_ipv4_network_order_and_ipv6_host_order(self):
        connection = Mock()
        inventory.bind_interface(connection, socket.AF_INET, 258)
        connection.setsockopt.assert_called_once_with(socket.IPPROTO_IP, 31, struct.pack('!I', 258))
        connection.reset_mock()
        inventory.bind_interface(connection, socket.AF_INET6, 258)
        connection.setsockopt.assert_called_once_with(socket.IPPROTO_IPV6, 31, struct.pack('=I', 258))

    def test_candidates_ignore_disconnected_loopback_and_link_local(self):
        rows = [
            dict(index=1, ipv6_index=1, status=1, kind=24, addresses=['127.0.0.1']),
            dict(index=2, ipv6_index=2, status=2, kind=6, addresses=['192.168.1.2']),
            dict(index=3, ipv6_index=3, status=1, kind=6, addresses=['169.254.1.2','fe80::1%3']),
            dict(index=4, ipv6_index=4, status=1, kind=6, addresses=['192.168.2.2','2001:db8::2'],
                 ipv4_metric=50, ipv6_metric=10)]
        self.assertEqual(inventory.direct_interfaces(rows), [(socket.AF_INET6, 4, 10), (socket.AF_INET, 4, 50)])

    def test_direct_environment_stays_isolated_and_single_nic_needs_no_bridge(self):
        channel = NetworkChannel(CHANNEL_DIRECT, 'direct')
        with patch.dict(os.environ, {'HTTP_PROXY': 'http://other.invalid:88', 'ALL_PROXY': 'socks5://other:99'}):
            normal = env_for_channel(channel)
            bridged = env_for_channel(channel, direct_endpoint='http://127.0.0.1:12345')
        self.assertNotIn('HTTP_PROXY', normal)
        self.assertEqual(normal['NO_PROXY'], '*')
        self.assertEqual(bridged['HTTP_PROXY'], 'http://127.0.0.1:12345')
        self.assertEqual(bridged['NO_PROXY'], '')
        self.assertNotIn('ALL_PROXY', bridged)
        with ProxyBridgePool() as pool, patch.object(inventory, 'adapter_snapshot', return_value=[]):
            self.assertEqual(pool.direct_proxy(), '')
            self.assertFalse(pool._bridges)

    def test_snapshot_records_route_failure_and_cancel(self):
        completed = subprocess.CompletedProcess([], 0, b'[{"InterfaceIndex":7,"RouteMetric":5}]')
        with patch.object(inventory, 'adapter_snapshot', return_value=[]), \
             patch.object(inventory.subprocess, 'run', return_value=completed) as run:
            result = inventory.network_snapshot()
        self.assertEqual(result['routes'][0]['InterfaceIndex'], 7)
        self.assertLessEqual(run.call_args.kwargs['timeout'], 8)
        with patch.object(inventory, 'adapter_snapshot', return_value=[]), \
             patch.object(inventory.subprocess, 'run', side_effect=subprocess.TimeoutExpired('test', 1)):
            self.assertIn('TimeoutExpired', inventory.network_snapshot()['errors'][0])
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            inventory.network_snapshot(cancel)


class NetworkExportTests(unittest.TestCase):
    def test_download_export_includes_network_and_other_categories_do_not_collect(self):
        from modules.log_services import export_logs
        from modules.display_privacy import masker_for
        snapshot = dict(schema_version=1, adapters=[dict(index=7, name='PrivateLabel',
                        addresses=['2001:db8:1:2:3:4:5:6'], dns=['192.168.2.1'])], routes=[], errors=[])
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(inventory, 'network_snapshot', return_value=snapshot) as collect, \
             patch.object(direct, 'recent_direct_events', return_value=[{'outcome':'fallback_connected','interface_index':7}]):
            path = Path(directory)/'network.zip'
            export_logs(path, 'download', [], masker=masker_for(['PrivateLabel']))
            collect.assert_called_once()
            with zipfile.ZipFile(path) as archive:
                data = json.loads(archive.read('network-info.json'))
                self.assertEqual(data['adapters'][0]['addresses'], ['2001:db8:1:2:3:4:5:6'])
                self.assertNotIn('PrivateLabel', archive.read('network-info.json').decode())
                self.assertEqual(data['direct_events'][0]['interface_index'], 7)
                self.assertEqual(json.loads(archive.read('diagnostic-index.json'))['network_information'],
                                 'network-info.json')
            collect.reset_mock()
            export_logs(Path(directory)/'other.zip', 'test', [])
            collect.assert_not_called()


if __name__ == '__main__':
    unittest.main()

