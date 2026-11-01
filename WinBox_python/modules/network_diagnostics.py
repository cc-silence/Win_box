"""\u6709\u754c\u7f51\u7edc\u8bca\u65ad\uff1a\u4fdd\u7559\u68c0\u6d4b\u73b0\u573a\uff0c\u4e0d\u6539\u53d8\u8054\u7f51\u7b56\u7565\u3002"""
from collections import OrderedDict, deque
from datetime import datetime, timezone
import base64
import copy
import ipaddress
import socket
import ssl
import threading
import time
from urllib.parse import unquote, urlsplit

_LOCK = threading.Lock()
_EVENTS = deque(maxlen=64)
_PROBES = OrderedDict()
PROBE_TARGET = 'www.mozilla.org'


def record_event(kind, **fields):
    """\u4fdd\u5b58\u7ed3\u6784\u5316\u5143\u6570\u636e\uff0c\u4e0d\u8bb0\u5f55\u8bf7\u6c42\u6b63\u6587\u548c\u51ed\u636e\u3002"""
    with _LOCK:
        _EVENTS.append(dict(at=datetime.now(timezone.utc).isoformat(), kind=kind, **fields))


def recent_network_events():
    """\u8fd4\u56de\u7ebf\u7a0b\u5b89\u5168\u526f\u672c\uff0c\u4f9b\u53cd\u9988\u5305\u5bfc\u51fa\u3002"""
    with _LOCK:
        return copy.deepcopy(list(_EVENTS))


def endpoint(proxy_url):
    """\u53ea\u4fdd\u7559\u534f\u8bae\u3001\u5730\u5740\u548c\u7aef\u53e3\uff0c\u4e22\u5f03\u8d26\u53f7\u548c\u53c2\u6570\u3002"""
    try:
        parsed = urlsplit(proxy_url)
        return dict(scheme=parsed.scheme, host=parsed.hostname, port=parsed.port)
    except ValueError:
        return dict(scheme='invalid')


def capture_attempt(channel, script, attempt_id=""):
    """\u5728\u540e\u53f0\u68c0\u6d4b\u5f00\u59cb\u65f6\u4fdd\u7559\u7f51\u5361\u72b6\u6001\uff0c\u4e0d\u53ea\u91c7\u96c6\u5bfc\u51fa\u65f6\u7684\u73b0\u573a\u3002"""
    from modules.platform_services.network_inventory import adapter_snapshot
    try:
        adapters = [{key: row.get(key) for key in
                     ('index', 'status', 'kind', 'ipv4_metric', 'ipv6_metric')}
                    | {key: row.get(key, [])[:4] for key in ('addresses', 'gateways', 'dns')}
                    for row in adapter_snapshot() if row.get('status') == 1][:8]
        record_event('attempt', attempt_id=attempt_id, script=script, channel=channel.name,
                     endpoint=endpoint(channel.proxy_url), adapters=adapters)
    except (OSError, ValueError) as error:
        record_event('inventory_failed', error=type(error).__name__)


def probe_failed_proxy(proxy_url, attempt_id=""):
    """\u5931\u8d25\u540e\u5206\u6bb5\u68c0\u67e5\u4ee3\u7406\uff0c\u6bcf\u7aef\u70b9\u6bcf\u5206\u949f\u6700\u591a\u4e00\u6b21\uff0c\u6700\u591a\u4e24\u79d2\u7f51\u7edc\u7b49\u5f85\u3002

    \u56fa\u5b9a\u76ee\u6807\u53ea\u505a\u63e1\u624b\uff0c\u4e0d\u53d1\u9001\u4e1a\u52a1\u8bf7\u6c42\uff1b\u7ed3\u679c\u4e0d\u4ee3\u8868\u539f\u7f51\u7ad9\u662f\u5426\u6b63\u5e38\u3002
    """
    try:
        parsed = urlsplit(proxy_url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        record_event('probe_skipped', attempt_id=attempt_id, reason='invalid_proxy_endpoint')
        return
    if host == 'localhost':
        host = '127.0.0.1'
    try:
        ipaddress.ip_address(host)
    except ValueError:
        record_event('probe_skipped', endpoint=endpoint(proxy_url), reason='non_numeric_proxy_host')
        return
    if parsed.scheme not in ('http', 'socks5h', 'socks4a'):
        record_event('probe_skipped', endpoint=endpoint(proxy_url), reason='unsupported_probe_scheme')
        return
    key = (parsed.scheme, host, parsed.port)
    start = time.monotonic()
    with _LOCK:
        if start - _PROBES.get(key, float('-inf')) < 60:
            return
        _PROBES[key] = start
        _PROBES.move_to_end(key)
        while len(_PROBES) > 32:
            _PROBES.popitem(last=False)
    connection = None
    stage = 'proxy_tcp'
    result = dict(attempt_id=attempt_id, endpoint=endpoint(proxy_url), target=PROBE_TARGET, synthetic=True)
    deadline = start + 2
    def remaining():
        value = deadline - time.monotonic()
        if value <= 0:
            raise TimeoutError('Diagnostic deadline exceeded')
        return value
    try:
        if parsed.scheme == 'http':
            connection = socket.create_connection((host, parsed.port or 80), timeout=remaining())
            result['local_address'] = connection.getsockname()[0]
            stage = 'http_connect'
            head = f'CONNECT {PROBE_TARGET}:443 HTTP/1.1\r\nHost: {PROBE_TARGET}:443\r\n'
            if parsed.username is not None:
                auth = f'{unquote(parsed.username)}:{unquote(parsed.password or "")}'.encode()
                head += 'Proxy-Authorization: Basic ' + base64.b64encode(auth).decode() + '\r\n'
            connection.settimeout(remaining())
            connection.sendall((head + '\r\n').encode('ascii'))
            reply = bytearray()
            while b'\r\n\r\n' not in reply:
                connection.settimeout(remaining())
                part = connection.recv(1)
                if not part:
                    raise EOFError('Proxy closed CONNECT')
                reply.extend(part)
                if len(reply) > 8192:
                    raise ValueError('Proxy header limit')
            status = bytes(reply).split(b'\r\n', 1)[0].split()
            if len(status) < 2 or not status[0].startswith(b'HTTP/'):
                raise ValueError('Malformed proxy response')
            result['http_status'] = int(status[1])
            if result['http_status'] != 200:
                raise OSError('CONNECT rejected')
        else:
            from modules.socks_transport import connect_via_socks
            stage = 'socks_connect'
            # Numeric localhost avoids unbounded proxy DNS in this diagnostic request.
            numeric_url = parsed._replace(netloc=parsed.netloc.replace('localhost', '127.0.0.1')).geturl()
            connection = connect_via_socks(numeric_url, PROBE_TARGET, 443, timeout=remaining())
            result['local_address'] = connection.getsockname()[0]
        stage = 'target_tls'
        context = ssl.create_default_context()
        connection.settimeout(remaining())
        connection = context.wrap_socket(connection, server_hostname=PROBE_TARGET)
        result['outcome'] = 'tls_connected'
    except (OSError, ValueError, EOFError) as error:
        result.update(outcome='failed', error=type(error).__name__,
                      error_code=getattr(error, 'winerror', None) or getattr(error, 'errno', None))
    finally:
        if connection is not None:
            connection.close()
        record_event('proxy_probe', stage=stage, elapsed_ms=round((time.monotonic()-start)*1000), **result)
