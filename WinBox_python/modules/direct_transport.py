"""直连 TCP 出口选择：系统路由优先，未连通时有界尝试其他网卡。"""
from collections import deque, OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
import errno
import ipaddress
import logging
import selectors
import socket
import threading
import time

from modules.platform_services.network_inventory import adapter_snapshot, direct_interfaces, bind_interface

_LOG = logging.getLogger('winbox.direct')
_EVENTS = deque(maxlen=64)
_EVENT_LOCK = threading.Lock()
_DNS_SLOTS = threading.BoundedSemaphore(4)
_DNS_LOCK = threading.Lock()
_DNS_QUERIES = {}
_DNS_CACHE = OrderedDict()
_new_socket = socket.socket
CONNECT_BUDGET = 2.5
FALLBACK_DELAY = .35
MAX_PENDING = 24


def recent_direct_events():
    """返回最近的有界出口记录，不含 URL、代理凭据或文件内容。"""
    with _EVENT_LOCK:
        return deepcopy(list(_EVENTS))


def _record(host, port, **details):
    with _EVENT_LOCK:
        _EVENTS.append(dict(at=datetime.now(timezone.utc).isoformat(), host=host[:253],
                            port=port, **deepcopy(details)))


def _resolve(host, port, deadline, stopped):
    """域名解析最多四个工作线程；系统解析卡住不拖住请求或退出。"""
    try:
        address = ipaddress.ip_address(host.split('%')[0])
        family = socket.AF_INET if address.version == 4 else socket.AF_INET6
        return [(family, socket.SOCK_STREAM, 0, '', (host, port))]
    except ValueError:
        pass
    key = (host, port)
    launch = False
    with _DNS_LOCK:
        cached = _DNS_CACHE.get(key)
        if cached and time.monotonic()-cached[0] < 30:
            _DNS_CACHE.move_to_end(key)
            return cached[1]
        _DNS_CACHE.pop(key, None)
        query = _DNS_QUERIES.get(key)
        if query is None:
            if not _DNS_SLOTS.acquire(blocking=False):
                raise OSError('Direct DNS resolver is busy')
            query = (threading.Event(), [])
            _DNS_QUERIES[key] = query
            launch = True
    done, outcome = query
    def work():
        try:
            records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            records = [row for family in (socket.AF_INET6, socket.AF_INET)
                       for row in [item for item in records if item[0] == family][:8]]
            outcome.append(records)
            with _DNS_LOCK:
                if records:
                    _DNS_CACHE[key] = (time.monotonic(), records)
                    while len(_DNS_CACHE) > 64:
                        _DNS_CACHE.popitem(last=False)
        except (OSError, UnicodeError) as error:
            outcome.append(error if isinstance(error, OSError) else OSError('DNS name encoding failed'))
        finally:
            with _DNS_LOCK:
                _DNS_QUERIES.pop(key, None)
            _DNS_SLOTS.release()
            done.set()
    if launch:
        worker = threading.Thread(target=work, daemon=True, name='WinBox-DirectDNS')
        try:
            worker.start()
        except RuntimeError:
            with _DNS_LOCK:
                _DNS_QUERIES.pop(key, None)
            _DNS_SLOTS.release()
            outcome.append(OSError('Unable to start direct DNS worker'))
            done.set()
            raise
    limit = min(deadline, time.monotonic() + 1.2)
    while not done.wait(.025):
        if stopped.is_set() or time.monotonic() >= limit:
            raise TimeoutError('Direct DNS resolution timed out')
    if isinstance(outcome[0], OSError):
        raise outcome[0]
    return outcome[0]


class DirectConnector:
    """每个转接所有者管理的直连器；只重选 TCP 出口，不重放 HTTP 请求。"""
    def __call__(self, host, port, server):
        deadline = time.monotonic() + CONNECT_BUDGET
        pending = {}
        winner = None
        returned = False
        fallback_started = False
        default_error = None
        attempts = []
        try:
            records = _resolve(host, port, deadline, server.stopped)
            addresses = []
            for family, kind, proto, _, address in records:
                if family in (socket.AF_INET, socket.AF_INET6) and (family, address) not in addresses:
                    addresses.append((family, address))
            # 各保留两个 IPv4/IPv6 地址，避免某一族占满名额。
            addresses = [item for family in (socket.AF_INET6, socket.AF_INET)
                         for item in [row for row in addresses if row[0] == family][:2]]
            if not addresses:
                raise OSError('Direct DNS returned no TCP addresses')
            with selectors.DefaultSelector() as selector:
                def start(family, address, index=0):
                    nonlocal winner, default_error
                    if server.stopped.is_set() or len(attempts) >= MAX_PENDING:
                        return
                    connection = _new_socket(family, socket.SOCK_STREAM)
                    attempt = {'family': int(family), 'interface_index': index, 'state': 'pending'}
                    attempts.append(attempt)
                    try:
                        server.track(connection)
                        if index:
                            bind_interface(connection, family, index)
                        connection.setblocking(False)
                        status = connection.connect_ex(address)
                        if status == 0:
                            attempt['state'] = 'connected'
                            winner = (connection, index)
                            pending[connection] = attempt
                            return
                        if status not in {errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY,
                                          10035, 10036, 10037}:
                            raise OSError(status, 'TCP connection failed')
                        pending[connection] = attempt
                        selector.register(connection, selectors.EVENT_WRITE)
                    except OSError as error:
                        attempt.update(state='failed', error=getattr(error, 'winerror', None) or error.errno)
                        pending.pop(connection, None)
                        server.untrack(connection)
                        connection.close()
                        if not index:
                            default_error = getattr(error, 'winerror', None) or error.errno

                for family, address in addresses:
                    start(family, address)
                    if winner:
                        break
                fallback_at = time.monotonic() + FALLBACK_DELAY
                while winner is None and not server.stopped.is_set():
                    now = time.monotonic()
                    if now >= deadline:
                        break
                    if not fallback_started and (now >= fallback_at or not pending):
                        fallback_started = True
                        try:
                            interfaces = direct_interfaces(adapter_snapshot())
                        except OSError:
                            interfaces = []
                        for family, index, _ in interfaces:
                            for addr_family, address in addresses:
                                if family == addr_family:
                                    start(family, address, index)
                                    if winner:
                                        break
                            if winner:
                                break
                    if winner or (fallback_started and not pending):
                        break
                    wait = min(.05, deadline - now)
                    for key, _ in selector.select(wait):
                        connection = key.fileobj
                        status = connection.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                        selector.unregister(connection)
                        attempt = pending[connection]
                        if status == 0:
                            attempt['state'] = 'connected'
                            winner = (connection, attempt['interface_index'])
                            break
                        pending.pop(connection)
                        attempt.update(state='failed', error=status)
                        index = attempt['interface_index']
                        server.untrack(connection)
                        connection.close()
                        if not index:
                            default_error = status
            if winner is None:
                raise OSError('No direct interface reached the destination within the connection budget')
            connection, index = winner
            connection.settimeout(10)
            if index:
                _record(host, port, outcome='fallback_connected', interface_index=index,
                        source=connection.getsockname()[0], default_error=default_error, attempts=attempts)
                _LOG.warning('Direct fallback connected: host=%s port=%s interface=%s', host, port, index)
            else:
                _record(host, port, outcome='system_connected', source=connection.getsockname()[0])
            returned = True
            return connection
        except OSError as error:
            with _DNS_LOCK:
                _DNS_CACHE.pop((host, port), None)
            _record(host, port, outcome='connection_failed', reason=type(error).__name__,
                    fallback_attempted=fallback_started, default_error=default_error, attempts=attempts)
            raise
        finally:
            for connection in pending:
                if not returned or connection is not winner[0]:
                    server.untrack(connection)
                    connection.close()

