"""跑包失败日志；密码明文与候选字典内容永不进日志。"""

from datetime import datetime, timezone
from pathlib import Path
import tempfile
from collections import deque
from uuid import uuid4


class FailureDiagnostic:
    """仅在失败时保存诊断；内存与文件均有界，不采集候选或密码。"""

    LIMIT = 1024 * 1024

    def __init__(self):
        self.lines = deque()
        self.size = 0
        self.truncated = False

    def append(self, line):
        """保留非敏感诊断行，超过容量时明确标记已丢弃早期输出。"""
        if not line.strip() or any(marker in line.lower() for marker in ("wpa*", "candidates", "hash.target")):
            return
        raw = (line + "\n").encode("utf-8")
        if len(raw) > self.LIMIT:
            raw = raw[-self.LIMIT:]
            self.truncated = True
        self.lines.append(raw)
        self.size += len(raw)
        while self.size > self.LIMIT:
            self.size -= len(self.lines.popleft())
            self.truncated = True

    def save(self):
        """只创建本次失败文件，不删除旧日志；写失败交由执行器如实报告。"""
        directory = Path(tempfile.gettempdir()) / "CrackTool" / "diagnostics"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"hashcat-failure-{uuid4().hex}.log"
        with path.open("xb") as stream:
            if self.truncated:
                stream.write(b"[Earlier output omitted: 1 MiB diagnostic limit]\n")
            stream.write(b"[Candidates and hash targets excluded]\n")
            for raw in self.lines:
                stream.write(raw)
        return str(path)


def append_crack_error(log_dir, action, target, reason, suggestion=""):
    """追加一条跑包失败记录并返回日志路径。

    参数 action 是导入/探测/跑包等动作名；target 是目标文件名（仅 basename，
    防绝对路径泄露用户目录结构）；reason/suggestion 是原因与建议。只写文件，
    不抛异常；调用方在后台线程使用。
    """

    try:
        directory = Path(tempfile.gettempdir()) / "CrackTool" / "diagnostics"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "crack-error.log"
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        lines = [f"[{stamp}] {action} | {Path(str(target or '')).name} | {reason}"]
        if suggestion:
            lines.append(f"建议：{suggestion}")
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        return str(path)
    except OSError:
        return ""
