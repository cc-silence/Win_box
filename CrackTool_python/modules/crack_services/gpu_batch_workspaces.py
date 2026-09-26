"""Bounded workspace ownership; adding targets never overwrites a checkpoint."""

import re
import time
from pathlib import Path
from uuid import uuid4

from modules.platform_services.owned_cache import checked_path
from .gpu_batch_results import BatchSession


class BatchWorkspaces:
    MAX_SESSIONS = 256
    MAX_BATCH = 128
    MAX_METADATA_BYTES = 32 * 1024 * 1024

    def __init__(self, root, exe, message):
        self.root, self.exe, self.message = root, exe, message
        self.sessions = []
        self.batch_limit = self.MAX_BATCH

    def recover(self, cancel=None):
        root = Path(self.root).resolve()
        if not root.exists():
            return
        folders, metadata_bytes = [], 0
        deadline = time.monotonic() + 30
        def check_budget():
            if cancel is not None and cancel.is_set():
                raise InterruptedError("GPU workspace recovery cancelled")
            if time.monotonic() > deadline:
                raise TimeoutError("GPU 批次恢复超过 30 秒，恢复文件已保留，请检查存储和 Hashcat 后重试。")
        for path in root.iterdir():
            check_budget()
            if re.fullmatch(r"gpu-batch(?:-[a-f0-9]{32})?", path.name):
                folders.append(path)
                if len(folders) > self.MAX_SESSIONS:
                    raise ValueError("保留的 GPU 批次超过安全上限；未删除恢复文件，请先完成已有任务。")
        for folder in sorted(folders):
            check_budget()
            checked_path(root, folder)
            for name in ("manifest.json", "manifest.recovery.json"):
                path = folder / name
                if path.exists():
                    metadata_bytes += checked_path(root, path).st_size
            if metadata_bytes > self.MAX_METADATA_BYTES:
                raise ValueError("GPU 批次元数据超过内存安全上限；恢复文件已保留，未跳过任务。")
            session = BatchSession(root, self.exe, self.message, folder=folder)
            session.recover(cancel)
            self.sessions.append(session)

    def pending_groups(self, pairs, source, names=()):
        """Reuse original membership before creating batches for new targets."""
        pending = {target.target_id: (target, plan) for target, plan in pairs}
        groups = []
        for session in self.sessions:
            if session.data is None:
                continue
            subset = [pending[m["target_id"]] for m in session.data["members"] if m["target_id"] in pending]
            if session.compatible(subset, source, names):
                groups.append((session, subset))
                for target, _ in subset:
                    pending.pop(target.target_id)
        return groups, list(pending.values())

    def acquire(self):
        for session in self.sessions:
            if not session.has_checkpoint():
                return session
        if len(self.sessions) >= self.MAX_SESSIONS:
            raise ValueError("保留的 GPU 批次达到安全上限；检查点未删除，请先完成已有任务。")
        root = Path(self.root).resolve()
        folder = root / ("gpu-batch-" + uuid4().hex if self.sessions else "gpu-batch")
        session = BatchSession(root, self.exe, self.message, folder=folder)
        self.sessions.append(session)
        return session
