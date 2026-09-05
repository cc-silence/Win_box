"""OpenWrt 抓包本地和远端工作目录模型。"""

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from modules.capture_services.openwrt.command_builder import quote_argument


def local_session_root():
    """返回本机抓包会话临时根目录，各任务会话子目录建在这里。

    优先使用 `%LOCALAPPDATA%\\WinBox\\capture-work`，不可用时回退到系统临时目录。
    会话中间产物（CSV、过滤表、快照）只放这里，不再直接堆进用户输出根目录；最终
    产物由 finalize_result_file 另行搬运。副作用：确保目录存在。
    """

    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    root = Path(base) / "WinBox" / "capture-work"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        root = Path(tempfile.gettempdir()) / "winbox-capture-work"
        root.mkdir(parents=True, exist_ok=True)
    return root


@dataclass(frozen=True)
class CaptureWorkspace:
    """一次抓包任务的唯一目录；远端路径始终使用 POSIX 语义。"""

    session_id: str
    local_dir: Path
    remote_dir: PurePosixPath


class CaptureWorkspaceFactory:
    """根据会话 ID 创建安全目录模型，不在构造时写远端文件。"""

    @staticmethod
    def create(session_id, local_root, remote_root):
        """返回本地/远端同名会话目录，拒绝空或含路径分隔符的 ID。"""

        safe_id = str(session_id or "").strip()
        if not safe_id or any(char in safe_id for char in "/\\"):
            raise ValueError("抓包会话 ID 不合法。")
        return CaptureWorkspace(
            safe_id,
            Path(local_root) / safe_id,
            PurePosixPath(str(remote_root)) / safe_id,
        )


class CaptureWorkspaceManager:
    """创建任务目录并通过 SFTP 原子同步文件。"""

    def __init__(self, ssh_client, command_runner):
        self.ssh_client = ssh_client
        self.command_runner = command_runner

    def create(self, workspace, cancel_event=None):
        """创建本地和远端唯一目录；不删除已有目录。"""

        workspace.local_dir.mkdir(parents=True, exist_ok=True)
        result = self.command_runner.run(
            "create_capture_workspace",
            f"mkdir -p {quote_argument(str(workspace.remote_dir))} && "
            f"chmod 700 {quote_argument(str(workspace.remote_dir))}",
            timeout=10,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0:
            raise RuntimeError(
                "创建 OpenWrt 抓包工作目录失败："
                + ((result.stderr or result.stdout).strip() or str(result.exit_code))
            )
        return workspace

    def download_atomic(self, remote_path, local_path):
        """下载到 `.part` 后原子替换，失败保留旧正式文件。"""

        sftp = self.ssh_client.open_sftp(timeout=10)
        local_path = Path(local_path)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = local_path.with_suffix(local_path.suffix + ".part")
        try:
            sftp.get(str(remote_path), str(temp_path))
            temp_path.replace(local_path)
            return local_path
        finally:
            temp_path.unlink(missing_ok=True)

    def upload_atomic(self, local_path, remote_path):
        """先上传为 `.part` 再远端改名，避免抓包工具读取到半写入的过滤文件。"""

        local_path = Path(local_path)
        if not local_path.is_file():
            raise FileNotFoundError(f"需要上传的文件不存在：{local_path}")
        sftp = self.ssh_client.open_sftp(timeout=10)
        remote_path = str(remote_path)
        temp_path = remote_path + ".part"
        try:
            sftp.put(str(local_path), temp_path)
            sftp.rename(temp_path, remote_path)
            return remote_path
        finally:
            try:
                sftp.remove(temp_path)
            except OSError:
                pass

    def cleanup_remote(self, workspace, cancel_event=None):
        """只删除本会话远端目录。"""

        result = self.command_runner.run(
            "cleanup_capture_workspace",
            f"rm -rf -- {quote_argument(str(workspace.remote_dir))}",
            timeout=10,
            cancel_event=cancel_event,
        )
        return result.exit_code == 0
