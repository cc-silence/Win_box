"""OpenWrt SSH/SFTP 会话所有者。"""

from dataclasses import dataclass
from contextlib import contextmanager
import base64
import hashlib
import threading
import time


class HostKeyConfirmationRequired(RuntimeError):
    """首次遇到未知主机指纹，需要主线程确认后才能继续连接。"""

    def __init__(self, host, port, fingerprint, key_type):
        super().__init__(f"首次连接需要确认 OpenWrt 主机指纹：{fingerprint}")
        self.host = host
        self.port = port
        self.fingerprint = fingerprint
        self.key_type = key_type


class HostKeyChangedError(RuntimeError):
    """已信任主机的指纹发生变化，必须阻止连接。

    携带已保存指纹和当前实际指纹，供主线程弹窗对比后决定是否替换重连。
    """

    def __init__(self, expected_fingerprint="", actual_fingerprint="", key_type=""):
        super().__init__(
            "OpenWrt 主机指纹与已保存记录不一致。可能是路由器重装、密钥更新，"
            "也可能连接到了其他设备；为安全起见已阻止登录。"
        )
        self.expected_fingerprint = str(expected_fingerprint or "")
        self.actual_fingerprint = str(actual_fingerprint or "")
        self.key_type = str(key_type or "")


@dataclass(frozen=True)
class HostKeyInfo:
    """远程 SSH 主机公钥的用户可见摘要，不包含密码。"""

    fingerprint: str
    key_type: str


class _ConfirmingHostKeyPolicy:
    """只接受调用方明确传入的指纹，未知或变化时中止连接。"""

    def __init__(self, owner, expected_fingerprint=""):
        self.owner = owner
        self.expected_fingerprint = str(expected_fingerprint or "")

    def missing_host_key(self, client, hostname, key):
        fingerprint = self.owner.fingerprint_for_key(key)
        if self.expected_fingerprint:
            if fingerprint != self.expected_fingerprint:
                raise HostKeyChangedError(
                    self.expected_fingerprint, fingerprint, key.get_name()
                )
            client.get_host_keys().add(hostname, key.get_name(), key)
            return
        raise HostKeyConfirmationRequired(
            hostname,
            self.owner._port,
            fingerprint,
            key.get_name(),
        )


class OpenWrtSshClient:
    """隔离 Paramiko，并管理连接、主机指纹和 SFTP 生命周期。

    参数：无。connect 在后台 worker 中调用；首次未知指纹抛出
    HostKeyConfirmationRequired，调用方必须在主线程确认后再次传入 accepted_fingerprint。
    副作用：connect/open_sftp 会联网；close 会关闭 SSH/SFTP；不写配置、不记录密码。
    """

    def __init__(self):
        self._client = None
        self._connecting_client = None
        self._sftp = None
        self._host = ""
        self._port = 22
        self._user = ""
        self._lock = threading.RLock()
        self._transfer_lock = threading.Lock()

    @contextmanager
    def transfer(self, cancel_event=None, timeout=120):
        """串行保护共享 SFTP 的完整事务，等待有界且响应任务取消。"""
        deadline = time.monotonic() + timeout
        acquired = False
        try:
            while not acquired:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("等待文件传输已取消。")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("等待共享文件传输超时，请缩短采集时间后重试。")
                acquired = self._transfer_lock.acquire(timeout=min(0.1, remaining))
            yield
        finally:
            if acquired:
                self._transfer_lock.release()

    @property
    def connected(self):
        """返回底层 SSH transport 是否仍处于活动状态。"""

        with self._lock:
            transport = self._client.get_transport() if self._client is not None else None
            return bool(transport is not None and transport.is_active())

    @staticmethod
    def fingerprint_for_key(key):
        """返回 OpenSSH 常用 SHA256 指纹，不包含可逆的密码或会话数据。"""

        digest = hashlib.sha256(key.asbytes()).digest()
        return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")

    def configure(self, host, port, user):
        """保存已标准化的非敏感连接参数，不联网、不保存密码。"""

        with self._lock:
            self._host = str(host).strip()
            self._port = int(port)
            self._user = str(user).strip()

    def connect(
        self,
        password="",
        expected_fingerprint="",
        timeout=15,
        auth_method="password",
        private_key_path="",
    ):
        """建立 SSH 连接并校验主机指纹。

        expected_fingerprint 为空时拒绝未知主机；已有指纹必须完全匹配，变化时抛出
        HostKeyChangedError。密码只作为本次调用参数传递，不写入对象或日志。
        """

        try:
            import paramiko
        except ImportError as exc:
            raise RuntimeError("缺少 Paramiko 依赖，请重新安装 WinBox 运行依赖。") from exc

        with self._lock:
            if self.connected:
                key = self._client.get_transport().get_remote_server_key()
                return HostKeyInfo(self.fingerprint_for_key(key), key.get_name())
            client = paramiko.SSHClient()
            self._connecting_client = client
            client.set_missing_host_key_policy(
                _ConfirmingHostKeyPolicy(self, expected_fingerprint)
            )
            method = "private_key" if auth_method == "private_key" else "password"
            connect_kwargs = {
                "hostname": self._host,
                "port": self._port,
                "username": self._user,
                "timeout": timeout,
                "banner_timeout": timeout,
                "auth_timeout": timeout,
                "allow_agent": False,
                "look_for_keys": False,
            }
            if method == "private_key":
                key_path = str(private_key_path or "").strip()
                if not key_path:
                    raise ValueError("私钥认证已启用，但没有选择 SSH 私钥文件。")
                connect_kwargs["key_filename"] = key_path
                # 页面在私钥模式下隐藏并清空密码字段；当前只使用未加密的 OpenSSH/PEM 私钥。
                connect_kwargs["passphrase"] = None
            else:
                connect_kwargs["password"] = str(password or "")
        try:
            client.connect(**connect_kwargs)
        except Exception:
            client.close()
            raise
        finally:
            with self._lock:
                if self._connecting_client is client:
                    self._connecting_client = None
        with self._lock:
            self._client = client
            transport = client.get_transport()
            try:
                # 长扫描/抓包期间控制连接可能长时间只有零星流量，中间设备会掐
                # 空闲 TCP；15 秒保活包把连接吊住，失败不影响本次登录。
                if transport is not None:
                    transport.set_keepalive(15)
            except Exception:
                pass
            key = client.get_transport().get_remote_server_key()
            return HostKeyInfo(self.fingerprint_for_key(key), key.get_name())

    def open_sftp(self, timeout=10, cancel_event=None):
        """限时打开 SFTP；超时或取消时关闭 SSH 以中断子系统请求。"""

        with self._lock:
            if not self.connected:
                raise RuntimeError("OpenWrt SSH 尚未连接，不能打开 SFTP。")
            if self._sftp is not None:
                return self._sftp
            client = self._client
        result = {}
        finished = threading.Event()

        def open_session():
            try:
                result["sftp"] = client.open_sftp()
            except Exception as exc:
                result["error"] = exc
            finally:
                finished.set()

        thread = threading.Thread(target=open_session, daemon=True, name="WinBoxOpenWrtSftp")
        thread.start()
        while not finished.wait(0.05):
            if cancel_event is not None and cancel_event.is_set():
                client.close()
                thread.join(timeout=1)
                raise RuntimeError("OpenWrt SFTP 探测已取消。")
            timeout -= 0.05
            if timeout <= 0:
                client.close()
                thread.join(timeout=1)
                raise TimeoutError("OpenWrt SFTP 子系统响应超时。")
        if "error" in result:
            raise result["error"]
        with self._lock:
            self._sftp = result["sftp"]
            return self._sftp

    def drop_sftp(self):
        """丢弃缓存的 SFTP 句柄，下次打开重建新会话；不碰主 SSH 连接。

        上传失败后调用，避免复用已坏的通道；正常完成时不要调用，
        复用长连接更省，不影响正确性。
        """

        with self._lock:
            self._sftp = None

    def exec_command(self, command, timeout=15):
        """返回 Paramiko command channel；具体读取和取消由 command_runner 负责。"""

        with self._lock:
            if not self.connected:
                raise RuntimeError("OpenWrt SSH 未连接。")
            stdin, stdout, stderr = self._client.exec_command(command, timeout=timeout)
            channel = stdout.channel
            channel.settimeout(0.2)
            return stdin, stdout, stderr, channel

    def close(self):
        """幂等关闭 SFTP 和 SSH；底层对象不存在时不做任何操作。"""

        with self._lock:
            connecting = self._connecting_client
            self._connecting_client = None
            if connecting is not None:
                connecting.close()
            for resource_name in ("_sftp", "_client"):
                resource = getattr(self, resource_name)
                if resource is not None:
                    try:
                        resource.close()
                    finally:
                        setattr(self, resource_name, None)
