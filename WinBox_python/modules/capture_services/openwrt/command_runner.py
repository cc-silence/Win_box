"""OpenWrt 远程短命令执行边界。"""

from dataclasses import dataclass
import time


def _transport_errors():
    """返回命令执行需要捕获的传输异常类型。

    Paramiko 整棵依赖树只在真正执行命令时加载，避免首次进入抓包页就支付
    冷导入成本；未安装时退化为 OSError，连接阶段已有明确的缺依赖提示。
    """

    try:
        from paramiko.ssh_exception import SSHException
    except ImportError:
        return (OSError,)
    return (OSError, SSHException)


@dataclass(frozen=True)
class RemoteCommandResult:
    """远程命令的结构化结果，避免页面解析 Paramiko 对象。"""

    command_name: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    cancelled: bool = False


class OpenWrtCommandRunner:
    """后续所有短命令的统一超时、取消和输出边界。

    当前架构阶段只保存 SSH 客户端引用，不执行命令。实现阶段必须使用参数构建器，
    且不得把密码、SSID 或用户路径写入日志。
    """

    def __init__(self, ssh_client):
        self.ssh_client = ssh_client

    def run(self, command_name, command, timeout, cancel_event=None):
        """执行短命令，按超时或取消关闭 channel 并返回结构化结果。

        参数：command_name 仅用于日志和 UI；command 必须由 command_builder 生成；timeout
        为秒；cancel_event 可选。副作用：会在已连接 OpenWrt 上执行 command。命令退出后
        会继续收尾排空，把飞行中的输出分段收全，避免截断导致解析丢键。
        """

        if timeout <= 0:
            raise ValueError("远程命令超时必须大于 0 秒。")
        stdin, stdout, stderr, channel = self.ssh_client.exec_command(command, timeout=timeout)
        del stdin
        out_chunks = []
        err_chunks = []
        deadline = time.monotonic() + timeout
        try:
            while not channel.exit_status_ready():
                if cancel_event is not None and cancel_event.is_set():
                    channel.close()
                    return RemoteCommandResult(command_name, -1, "".join(out_chunks), "".join(err_chunks), cancelled=True)
                if time.monotonic() >= deadline:
                    channel.close()
                    return RemoteCommandResult(command_name, -1, "".join(out_chunks), "".join(err_chunks), timed_out=True)
                if channel.recv_ready():
                    out_chunks.append(channel.recv(65536).decode("utf-8", errors="replace"))
                if channel.recv_stderr_ready():
                    err_chunks.append(channel.recv_stderr(65536).decode("utf-8", errors="replace"))
                time.sleep(0.05)
            # 退出后收尾：输出可能分多个 TCP 段到达，单次排空会截断；连续两次无新数据
            # 才认定结束，最多 grace 秒，避免把飞行中的分段误判为结束。
            settle_until = time.monotonic() + 2.0
            while time.monotonic() < settle_until:
                if cancel_event is not None and cancel_event.is_set():
                    channel.close()
                    return RemoteCommandResult(command_name, -1, "".join(out_chunks), "".join(err_chunks), cancelled=True)
                drained = False
                while channel.recv_ready():
                    out_chunks.append(channel.recv(65536).decode("utf-8", errors="replace"))
                    drained = True
                while channel.recv_stderr_ready():
                    err_chunks.append(channel.recv_stderr(65536).decode("utf-8", errors="replace"))
                    drained = True
                if not drained:
                    time.sleep(0.1)
                    if not channel.recv_ready() and not channel.recv_stderr_ready():
                        break
            return RemoteCommandResult(
                command_name,
                channel.recv_exit_status(),
                "".join(out_chunks),
                "".join(err_chunks),
            )
        except _transport_errors() as exc:
            channel.close()
            return RemoteCommandResult(command_name, -1, "".join(out_chunks), f"{type(exc).__name__}: {exc}")
        finally:
            channel.close()
