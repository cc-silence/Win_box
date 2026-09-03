"""OpenWrt 抓包本地和远端工作目录模型。"""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath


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
