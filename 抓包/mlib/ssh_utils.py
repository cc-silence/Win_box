__all__ = [
    'ssh_connect',
    'SSHClientWarp',
    'LE',
]

import collections
import io
import os
import enum
import socket
import tempfile
import time
import threading
from contextlib import suppress

import select
from random import Random

import paramiko
from PySide6.QtCore import QThread, QObject, Signal

from mlib.file_tool import StringUtils
from mlib.threading_utils import MutexContextManager
from mlib.ip_utils import ip_ver
from mlib.loginfo import get_logger_safe

LOG = get_logger_safe('ssh_utils')

_once_lock = threading.Lock()

"""
Pty
vt52
vt100
vt102
vt220
vt340
vt420
vt520
xterm
xterm-vt220
xterm-color
xterm-256color
ansi
"""

LF = '\n'
CRLF = '\r\n'
LE = CRLF


def ssh_connect(ssh_client: paramiko.SSHClient,
                hostname,
                port=paramiko.config.SSH_PORT,
                username=None,
                password=None,
                pkey=None,
                **kwargs) -> paramiko.SSHClient:
    __doc__ = paramiko.SSHClient.__doc__

    ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy)

    if isinstance(pkey, str):
        pkey = paramiko.RSAKey.from_private_key(io.StringIO(pkey))

    # 兼容无密码登录
    if password == '':
        with suppress(paramiko.ssh_exception.AuthenticationException):
            ssh_client.connect(hostname, port, username=username, password='', pkey=pkey, **kwargs)
        ssh_client.get_transport().auth_none(username)
    else:
        ssh_client.connect(hostname, port, username=username, password=password, pkey=pkey, **kwargs)
    return ssh_client


def ssh_exec(ssh_client: paramiko.SSHClient, cmd: str, bufsize=1, timeout=None, get_pty=False, environment=None):
    # # breakpoint()
    for i in range(3):
        try:
            stdin, stdout, stderr = ssh_client.exec_command(
                cmd,
                bufsize=bufsize,
                timeout=timeout,
                get_pty=get_pty,
                environment=environment
            )
            break
        except paramiko.SSHException:
            transport = ssh_client.get_transport()
            if not transport.active or i == 2:
                raise
            time.sleep(0.05)

    stdin = io.TextIOWrapper(stdin, encoding='utf8')
    stdout = io.TextIOWrapper(stdout, encoding='utf8')
    stderr = io.TextIOWrapper(stderr, encoding='utf8')
    return stdin, stdout, stderr,


def ssh_exists(ssh_client: paramiko.SSHClient, path):
    stdin, stdout, stderr = ssh_exec(ssh_client, f'ls {path}>> /dev/null && echo $?')
    code = stdout.read()
    return code.rstrip(LE) == '0'


def ssh_curdir(ssh_client):
    stdin, stout, stderr = ssh_exec(ssh_client, 'pwd')
    curdir = stout.read().rstrip(f' {LE}')
    return curdir


def ssh_chdir(ssh_client, path):
    ssh_exec(ssh_client, f'ch {path}')


def ssh_isdir(ssh_client: paramiko.SSHClient, path):
    """
    返回路径path是否是目录
    :param ssh_client:
    :param path:
    :return:
    """
    stdin, stdout, stderr = ssh_exec(ssh_client, f'if [ -d "{path}" ]; then echo 1; fi')
    res = stdout.read()
    return bool(res)


def ssh_isfile(ssh_client: paramiko.SSHClient, path):
    """
    返回路径path是否是文件
    :param ssh_client:
    :param path:
    :return:
    """
    stdin, stdout, stderr = ssh_exec(ssh_client, f'if [ -e "{path}" ]; then echo 1; fi')
    res = stdout.read()
    return bool(res)


def ssh_islink(ssh_client: paramiko.SSHClient, path):
    """
    返回路径path是否是符号链接
    :param ssh_client:
    :param path:
    :return:
    """
    stdin, stdout, stderr = ssh_exec(ssh_client, f'if [ -L "{path}" ]; then echo 1; fi')
    res = stdout.read()
    return bool(res)


def ssh_remove(ssh_client: paramiko.SSHClient, path):
    stdin, stdout, stderr = ssh_exec(ssh_client, f'rm -rf {path}>> /dev/null && echo $?')
    code = stdout.read()
    return isinstance(code, str) and code.rstrip(LE) == '0'


def ssh_makedirs(ssh_client: paramiko.SSHClient, name, mode=777, exist_ok=False):
    """makedirs(name [, mode=0o777][, exist_ok=False])

    Super-mkdir; create a leaf directory and all intermediate ones.  Works like
    mkdir, except that any intermediate path segment (not just the rightmost)
    will be created if it does not exist. If the target directory already
    exists, raise an OSError if exist_ok is False. Otherwise no exception is
    raised.  This is recursive.

    """
    curdir = ssh_curdir(ssh_client)
    head, tail = os.path.split(name)
    if not tail:
        head, tail = os.path.split(head)

    if head and tail and not ssh_exists(ssh_client, head):
        try:
            ssh_makedirs(ssh_client, head, exist_ok=exist_ok)
        except FileExistsError:
            # Defeats race condition when another thread created the path
            pass
        cdir = curdir
        if isinstance(tail, bytes):
            cdir = bytes(curdir, 'ASCII')
        if tail == cdir:  # xxx/newdir/. exists if xxx/newdir exists
            return
    try:
        ssh_exec(ssh_client, f'mkdir -m {mode} {name}')
    except OSError:
        # Cannot rely on checking for EEXIST, since the operating system
        # could give priority to other errors like EACCES or EROFS
        if not exist_ok or not ssh_isdir(ssh_client, name):
            raise


class SSHClientPathWarp:
    def __init__(self, ssh_client):
        self._ssh_warp: 'SSHClientWarp' = ssh_client

    def _convert_home(self, path):
        if path and path[0] == '~':
            home_dir = self.ssh_warp.getenv('HOME')
            path = f"{home_dir}{path[1:]}"
        return path

    @property
    def ssh_warp(self):
        return self._ssh_warp

    def exists(self, path: str):
        path = self._convert_home(path)
        return ssh_exists(self.ssh_warp.ssh_client, path)

    def chdir(self, path):
        path = self._convert_home(path)
        return ssh_chdir(self.ssh_warp.ssh_client, path)

    def curdir(self):
        return ssh_curdir(self.ssh_warp.ssh_client)

    def isdir(self, path):
        path = self._convert_home(path)
        return ssh_isdir(self.ssh_warp.ssh_client, path)

    def isfile(self, path):
        path = self._convert_home(path)
        return ssh_isfile(self.ssh_warp.ssh_client, path)

    def islink(self, path):
        path = self._convert_home(path)
        return ssh_islink(self.ssh_warp.ssh_client, path)

    def remove(self, path):
        path = self._convert_home(path)
        return ssh_remove(self.ssh_warp.ssh_client, path)

    def makedirs(self, name, mode=777, exist_ok=False):
        name = self._convert_home(name)
        return ssh_makedirs(self.ssh_warp.ssh_client, name, mode, exist_ok=exist_ok)

    def unique_filename(self, directory: str, name: str, suffix: str = ''):
        """
        生成一个独一无二的文件名
        :param directory: 文件所在目录
        :param name: 文件名
        :param suffix: 文件后缀  格式: .txt
        :return:
        """
        directory = self._convert_home(directory).rstrip('/\\')
        filename = f'{directory}/{name}{suffix}'
        index = 1
        while self.exists(filename):
            filename = f'{directory}/{name}{index}{suffix}'
            index += 1
        return filename


class _RandomNameSequence:
    characters = "abcdefghijklmnopqrstuvwxyz0123456789_"

    def __init__(self, lenght=8):
        self._lenght = lenght
        self._rng = None
        self._rng_pid = None

    @property
    def rng(self):
        _pid = os.getpid()
        if _pid != self._rng_pid:
            self._rng = Random()
            self._rng_pid = _pid
        return self._rng

    def __iter__(self):
        return self

    def __next__(self):
        letters = self.rng.choices(self.characters, k=self._lenght)
        return ''.join(letters)


_name_sequence = None


def _get_candidate_names():
    """Common setup sequence for all user-callable interfaces."""

    global _name_sequence
    if _name_sequence is None:
        _once_lock.acquire()
        try:
            if _name_sequence is None:
                _name_sequence = _RandomNameSequence()
        finally:
            _once_lock.release()
    return _name_sequence


class TmpFile:
    def __init__(self, ssh_client):
        self._ssh_warp: 'SSHClientWarp' = ssh_client

    @property
    def ssh(self) -> "SSHClientWarp":
        return self._ssh_warp

    @property
    def tempdir(self):
        return '/tmp'

    def get_tempfile(self, filename=None, suffix=None, tempdir=None):
        if tempdir:
            self.ssh.path.makedirs(tempdir, exist_ok=True)
        else:
            tempdir = self.mk_tmp()

        if not filename:
            filename = _get_candidate_names()
        if not suffix:
            suffix = ''
        else:
            suffix = '.%s' % suffix.lstrip('.')
        return self._ssh_warp.path.unique_filename(tempdir, filename, suffix)

    def get_tmp(self, tempdir=None):
        if tempdir is None:
            tempdir = self.tempdir
        names = _get_candidate_names()
        for seq in range(tempfile.TMP_MAX):
            name = next(names)
            result = f'{tempdir}/{name}'
            if not self.ssh.path.isdir(result):
                return result
        return None

    def mk_tmp(self, tempdir=None):
        """

        在/tmp目录下创建临时目录并返回路径
        :param dirname: 临时目录内的子目录
        :return:
        """
        result = self.get_tmp(tempdir)
        while self.ssh.path.exists(result):
            result = self.get_tmp(tempdir)
        self.ssh.path.makedirs(result)
        return result


class SSHProxyType(enum.IntEnum):
    """SSH验证方式"""

    Http = enum.auto()
    Socks5 = enum.auto()


SSHProxyTypeMap = {
    'HTTP': SSHProxyType.Http,
    'SOCKS5': SSHProxyType.Socks5
}

SSHProxyTypeNameMap = {
    SSHProxyType.Http: "HTTP",
    SSHProxyType.Socks5: "SOCKS5",
}


class SSHProxy:
    def __init__(self, data):
        """

        :param data:
              {
                    "use": False,
                    "type": SSHProxyType.Socks5,
                    "address": "127.0.0.1",
                    "port": 9141
              },
        """
        self._data: dict = data

    @property
    def data(self):
        return self._data

    @property
    def use(self):
        return self.data['use']

    @property
    def type(self):
        return self.data['type']

    @property
    def address(self):
        return self.data['address']

    @property
    def port(self):
        return self.data['port']


class SSHClientWarp(MutexContextManager):
    def __init__(self, ssh_client=None):
        super(SSHClientWarp, self).__init__()
        self._ssh_client: paramiko.SSHClient = ssh_client
        self._path = SSHClientPathWarp(self)
        self._tmp = TmpFile(self)
        self._ssh_proxy = None
        self._local_proxy_sock = None

    def from_warp(self, other):
        self._ssh_client = other.ssh_client
        self._ssh_proxy = other._ssh_proxy
        self._local_proxy_sock = other._local_proxy_sock

    def change_client(self, ssh_client):
        with self:
            self._ssh_client = ssh_client

    def connect(self, host, port, username=None, password=None, proxy=None, **kwargs):
        ip_version = ip_ver(host)
        if ip_version == 0:
            raise TypeError("服务器地址错误！")
        if proxy:
            self._ssh_proxy = SSHProxy(proxy)
            proxy_ip_version = ip_ver(self._ssh_proxy.address)
            if proxy_ip_version == 0:
                raise TypeError("代理服务器地址错误!")
            if proxy_ip_version == 6:
                raise TypeError("代理服务器地址错误，暂不支持IPv6的代理服务器!")
            self.sock_(host, port, self._ssh_proxy, proxy_ip_version)
            kwargs['sock'] = self._local_proxy_sock
        with self:
            ssh_client = paramiko.SSHClient()
            ssh_client = ssh_connect(ssh_client, host, port, username=username, password=password, **kwargs)
            self._ssh_client = ssh_client

    # 代理设置
    def sock_(self, address, port, ssh_proxy: SSHProxy, ip_version: int = False):
        import socks
        if ssh_proxy.use:
            self._local_proxy_sock = socks.socksocket(socket.AF_INET6 if ip_version == 6 else socket.AF_INET,
                                                      socket.SOCK_STREAM)
            type = {SSHProxyType.Http: socks.PROXY_TYPE_HTTP, SSHProxyType.Socks5: socks.PROXY_TYPE_SOCKS5}
            self._local_proxy_sock.set_proxy(type[ssh_proxy.type], ssh_proxy.address,
                                             ssh_proxy.port, )
        else:
            self._local_proxy_sock = socket.socket(socket.AF_INET6 if ip_version == 6 else socket.AF_INET,
                                                   socket.SOCK_STREAM)
        self._local_proxy_sock.settimeout(10)
        if ip_version == 6:
            addrinfo = socket.getaddrinfo(address, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
            self._local_proxy_sock.connect(addrinfo[0][-1])
        else:
            self._local_proxy_sock.connect((address, port))

    def close(self):
        with self:
            if self.ssh_client:
                self.ssh_client.close()
                self._ssh_client = None
            if hasattr(self, 'scok'):
                self._local_proxy_sock.close()

    @property
    def active(self):
        with self:
            return self.ssh_client and self.ssh_client.get_transport().active

    @property
    def ssh_client(self):
        return self._ssh_client

    @property
    def ssh_proxy(self):
        return self._ssh_proxy

    @property
    def path(self) -> SSHClientPathWarp:
        return self._path

    @property
    def tmp(self):
        return self._tmp

    def getenv(self, env):
        return self.exec_read("echo ${%s}" % env).rstrip(LE)

    def exec(self, cmd, bufsize=1, timeout=None, get_pty=None, environment=None):
        """
        执行命令行
        :param cmd:
        :param bufsize:
        :param timeout:
        :param get_pty:
        :param environment:
        :return: stdin, stdout, stderr
        不要直接exec(...)[num].read()
        请使用：来确保能够读取到输出
        res = exec(...) or i,o,r = exec(...)
        res[num].read()
        """
        if get_pty is None:
            is_main_thread = True
            # is_main_thread = get_app().thread() == QThread.currentThread()
            get_pty = not is_main_thread
        with self:
            # get_pty 可以防止调用后无法获取返回信息
            return ssh_exec(
                self.ssh_client, cmd,
                bufsize=bufsize,
                timeout=timeout,
                get_pty=get_pty,
                environment=environment
            )

    def exec_read(self, cmd, bufsize=1, timeout=None, get_pty=None, environment=None):
        res = self.exec(cmd, bufsize=bufsize, timeout=timeout, get_pty=get_pty, environment=environment)
        channel = res[1].buffer.channel
        while not channel.exit_status_ready():
            time.sleep(0.005)
        return res[1].read()

    def exec_cmd(self, cmd, *, show_result=True, show_cmd=True, rm_lf=False, get_pty=True):
        """

        :param cmd:
        :param show_result: 是否在软件console中输出返回信息
        :param show_cmd: 命令执行前是否显示到软件console中
        :param rm_lf: 是否删除返回结果的末尾换行符
        :param get_pty: 是否使用伪终端
        :return: 命令执行的打印信息
        """

        if isinstance(cmd, (tuple, list)):
            cmd = self.build_cmd(cmd)

        if show_cmd:
            LOG.debug(f'command: {cmd}')

        if self.active:
            result = self.exec(cmd, get_pty=get_pty)
        else:
            result = "连接已断开"
        if isinstance(result, str):
            LOG.debug(f'result: {result}')
        else:
            stdout = result[1]
            channel = stdout.buffer.channel  # 通道
            channel: paramiko.Channel
            results = []

            cache = []
            LOG.debug(f'result begin')

            while not channel.exit_status_ready():
                read_list, _, _ = select.select([channel.fileno()], [], [])
                if not read_list:
                    continue
                text, data = self._read_ssh_buffer(channel)
                self._dispose_cache(cache, text, data, results)

                if text and show_result:
                    cache.clear()
                    LOG.debug(text.strip())

            text, data = self._read_ssh_buffer(channel)
            text, data = self._dispose_cache(cache, text, data, results)
            if text and show_result:
                LOG.debug(text)
            result = StringUtils.decoded(b''.join(results))
            if result is None:
                result = str(b''.join(results))
            LOG.debug(f'result end')

        return result.rstrip(LE) if rm_lf else result

    def call_cmd(self, cmd, *, show_result=True, show_cmd=True, rm_lf=False, get_pty=True):
        """

        :param cmd:
        :param show_result: 是否在软件console中输出返回信息
        :param show_cmd: 命令执行前是否显示到软件console中
        :param rm_lf: 是否删除返回结果的末尾换行符
        :param get_pty: 是否使用伪终端
        :return: 命令执行的打印信息
        """
        exit_status = 0
        if isinstance(cmd, (tuple, list)):
            cmd = self.build_cmd(cmd)

        if show_cmd:
            LOG.debug(f'command: {cmd}')

        if self.active:
            result = self.exec(cmd, get_pty=get_pty)
        else:
            result = "连接已断开"
        if isinstance(result, str):
            LOG.debug(f'result: {result}')
        else:
            stdout = result[1]
            channel = stdout.buffer.channel  # 通道
            channel: paramiko.Channel
            results = []

            cache = []
            LOG.debug(f'result begin')

            while not channel.exit_status_ready():
                read_list, _, _ = select.select([channel.fileno()], [], [])
                if not read_list:
                    continue
                text, data = self._read_ssh_buffer(channel)
                self._dispose_cache(cache, text, data, results)

                if text and show_result:
                    cache.clear()
                    LOG.debug(text.strip())

            text, data = self._read_ssh_buffer(channel)
            text, data = self._dispose_cache(cache, text, data, results)
            if text and show_result:
                LOG.debug(text)
            result = StringUtils.decoded(b''.join(results))
            if result is None:
                result = str(b''.join(results))
            LOG.debug(f'result end')
            exit_status = channel.exit_status

        return exit_status, result.rstrip(LE) if rm_lf else result

    @staticmethod
    def _dispose_cache(cache, text, data, results=None):
        if data and results is not None:
            results.append(data)

        if (text is None or cache) and data:
            cache.append(data)

        if len(cache) >= 2:  # 如果存在上次没能处理的缓存，合并本次的结果处理这些缓存
            # data = b''.join(cache)
            text = StringUtils.decoded(b''.join(cache))
            if text is not None:
                cache.clear()

        return text, data

    def open_sftp(self):
        with self:
            from .sftp_utils import SFTPWarp
            return SFTPWarp(self.ssh_client.open_sftp())

    def build_cmd(self, args):
        return '\n'.join(args)

    @staticmethod
    def _read_ssh_buffer(channel, chunk=1024):
        buffer_list = []

        buffer_size = chunk
        while buffer_size == chunk:
            try:
                buf = channel.recv(chunk)
            except Exception:
                buf = b''
            buffer_size = len(buf)
            buffer_list.append(buf)
        data = b''.join(buffer_list)
        text = StringUtils.decoded(data)
        return text, data

    @classmethod
    def read_channel(cls, channel, chunk=1024):
        """
        读取channel中的数据并返回解码和未解码的数据
        :param channel: 通道
        :param chunk: 块 默认为1024
        :return: text: str, data: bytes
        """
        return cls._read_ssh_buffer(channel, chunk)

    @classmethod
    def dispose_cache(cls, cache, text, data, results=None):
        return cls._dispose_cache(cache, text, data, results)


class SSHLinuxCommend:
    def __init__(self, ssh_warp: SSHClientWarp):
        self._ssh_warp = ssh_warp

    @property
    def ssh_warp(self) -> SSHClientWarp:
        return self._ssh_warp

    @property
    def active(self):
        return self.ssh_warp and self.ssh_warp.active

    def exec(self, *args, **kwargs):
        return self.ssh_warp.exec(*args, **kwargs)

    def killall(self, process_name):
        res = self.ssh_warp.exec(f'killall {process_name}')
        return res[1].read()


def test_ssh_connect():
    host = '192.168.11.1'
    port = 22
    username = 'root'
    password = ' '

    # ssh_client = paramiko.SSHClient()
    # ssh_client = ssh_connect(ssh_client, host, port, username=username, password=password)

    ssh_warp = SSHClientWarp()
    ssh_warp.connect(host, port, username=username, password=password)
    stdin, stdout, stderr = ssh_warp.exec('opkg info aircrack-ng')
    print(stdout.read())
    # ssh_client.close()


class SSHMonitor(QObject):
    _thread: QThread

    class _SSHMonitorThread(QThread):
        def __init__(self, transport, monitor, parent=None):
            super().__init__(parent)
            self._monitor = monitor
            self._transport = transport

        def run(self) -> None:
            try:
                transport: paramiko.Transport = self._transport
                transport.join()
            finally:
                self._monitor.closed.emit()

    def __init__(self, parent=None):
        super(SSHMonitor, self).__init__(parent)
        self._thread = None

    def start(self, transport):
        self._thread = type(self)._SSHMonitorThread(transport, self)
        # self._thread.finished.connect(lambda: self.closed.emit())
        self._thread.start()

    closed = Signal()  # SSH已退出


if __name__ == "__main__":
    test_ssh_connect()
