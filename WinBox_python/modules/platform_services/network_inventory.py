"""Windows 网卡与路由只读快照，不修改系统网络配置。"""
import ctypes as C
import ipaddress
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
from datetime import datetime, timezone

from .runtime import is_windows, subprocess_creationflags


class _SocketAddress(C.Structure):
    _fields_ = [('address', C.c_void_p), ('length', C.c_int)]


class _Address(C.Structure):
    pass


_Address._fields_ = [('alignment', C.c_uint64), ('next', C.POINTER(_Address)),
                    ('socket', _SocketAddress)]


class _Adapter(C.Structure):
    pass


_Adapter._fields_ = [
    ('length', C.c_uint32), ('index', C.c_uint32), ('next', C.POINTER(_Adapter)),
    ('name', C.c_char_p), ('unicast', C.POINTER(_Address)), ('anycast', C.c_void_p),
    ('multicast', C.c_void_p), ('dns', C.POINTER(_Address)), ('suffix', C.c_wchar_p),
    ('description', C.c_wchar_p), ('friendly', C.c_wchar_p), ('mac', C.c_ubyte * 8),
    ('mac_length', C.c_uint32), ('flags', C.c_uint32), ('mtu', C.c_uint32),
    ('kind', C.c_uint32), ('status', C.c_uint32), ('ipv6_index', C.c_uint32),
    ('zones', C.c_uint32 * 16), ('prefix', C.c_void_p), ('tx_speed', C.c_uint64),
    ('rx_speed', C.c_uint64), ('wins', C.c_void_p), ('gateways', C.POINTER(_Address)),
    ('ipv4_metric', C.c_uint32), ('ipv6_metric', C.c_uint32),
]


def _addresses(pointer):
    values = []
    for _ in range(256):
        if not pointer:
            break
        entry = pointer.contents
        raw = C.string_at(entry.socket.address, entry.socket.length) if entry.socket.address else b''
        if len(raw) >= 8:
            family = struct.unpack_from('H', raw)[0]
            if family == socket.AF_INET:
                values.append(socket.inet_ntop(family, raw[4:8]))
            elif family == socket.AF_INET6 and len(raw) >= 28:
                value = socket.inet_ntop(family, raw[8:24])
                scope = struct.unpack_from('I', raw, 24)[0]
                values.append(value + (f'%{scope}' if scope else ''))
        pointer = entry.next
    return values


def adapter_snapshot():
    """用原生 API 读取网卡、IP、DNS、网关和优先级；不启动外部进程。"""
    if not is_windows():
        return []
    api = C.WinDLL('iphlpapi').GetAdaptersAddresses
    api.argtypes = [C.c_uint32, C.c_uint32, C.c_void_p, C.c_void_p, C.POINTER(C.c_uint32)]
    api.restype = C.c_uint32
    size = C.c_uint32(16384)
    for _ in range(3):
        if size.value > 1024 * 1024:
            raise OSError('Adapter inventory exceeds limit')
        buffer = C.create_string_buffer(size.value)
        code = api(socket.AF_UNSPEC, 0x80 | 2 | 4, None, buffer, C.byref(size))
        if code == 111:
            continue
        if code == 232:
            return []
        if code:
            raise OSError(code, 'GetAdaptersAddresses failed')
        pointer = C.cast(buffer, C.POINTER(_Adapter))
        rows = []
        for _ in range(256):
            if not pointer:
                return rows
            entry = pointer.contents
            if entry.length < C.sizeof(_Adapter):
                raise OSError('Unsupported adapter structure')
            rows.append(dict(index=entry.index, ipv6_index=entry.ipv6_index,
                             name=entry.friendly or '', status=entry.status, kind=entry.kind,
                             addresses=_addresses(entry.unicast), dns=_addresses(entry.dns),
                             gateways=_addresses(entry.gateways), ipv4_metric=entry.ipv4_metric,
                             ipv6_metric=entry.ipv6_metric))
            pointer = entry.next
        raise OSError('Adapter count exceeds limit')
    raise OSError('Adapter inventory changed repeatedly')


def direct_interfaces(rows):
    """返回可尝试的出口；排除断开、回环和只有链路地址的网卡。"""
    result = []
    for row in rows:
        if row.get('status') != 1 or row.get('kind') == 24:
            continue
        families = set()
        for address in row.get('addresses', []):
            value = ipaddress.ip_address(address.split('%')[0])
            if not (value.is_loopback or value.is_link_local or value.is_unspecified):
                families.add(socket.AF_INET if value.version == 4 else socket.AF_INET6)
        for family in families:
            key = 'index' if family == socket.AF_INET else 'ipv6_index'
            metric = 'ipv4_metric' if family == socket.AF_INET else 'ipv6_metric'
            if row.get(key):
                result.append((family, row[key], row.get(metric, 0)))
    return sorted(result, key=lambda item: (item[2], item[1], item[0]))[:16]


def bind_interface(connection, family, index):
    """仅为当前连接指定出口，IPv4 索引使用网络字节序。"""
    level = socket.IPPROTO_IP if family == socket.AF_INET else socket.IPPROTO_IPV6
    value = struct.pack('!I' if family == socket.AF_INET else '=I', index)
    connection.setsockopt(level, 31, value)


def network_snapshot(cancel=None, timeout=8):
    """后台导出当前网络状态；命令有时限，不收集 MAC、主机名或代理密码。"""
    result = {'schema_version': 1, 'captured_at': datetime.now(timezone.utc).isoformat(),
              'note': 'Network state at export time; interface indices identify fallback attempts.',
              'adapters': [], 'routes': [], 'errors': []}
    if cancel is not None and cancel.is_set():
        raise InterruptedError('Network snapshot cancelled')
    try:
        result['adapters'] = adapter_snapshot()
    except OSError as error:
        result['errors'].append(type(error).__name__ + ': adapter inventory failed')
    if not is_windows():
        return result
    command = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
               "$ErrorActionPreference='Stop';"
               "@(Get-NetRoute -PolicyStore ActiveStore | Select-Object -First 512 "
               "InterfaceIndex,AddressFamily,DestinationPrefix,NextHop,RouteMetric,State)"
               " | ConvertTo-Json -Depth 3 -Compress")
    shell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        completed = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-Command', command],
                                   capture_output=True, timeout=max(.1, min(timeout, 8)),
                                   creationflags=subprocess_creationflags())
        if completed.returncode:
            raise OSError('Route query failed')
        rows = json.loads(completed.stdout.decode('utf-8-sig') or '[]')
        result['routes'] = rows if isinstance(rows, list) else [rows]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result['errors'].append(type(error).__name__ + ': route inventory failed')
    if cancel is not None and cancel.is_set():
        raise InterruptedError('Network snapshot cancelled')
    return result

