"""根据任务规模和总预算选择串行或分区存储，兼容已存在的单库检查点。"""

import os

from .wordlist_parallel_store import ParallelEntries
from .wordlist_parallel_worker import shard_path
from .wordlist_resume_store import output_rows


def resource_plan(request, total_bytes):
    """不按进程重复分配预算；为主进程、传输副本和工作进程保留空间。"""
    cores = os.cpu_count() or 1
    budget = request.memory_mb
    try:
        import psutil
    except ImportError:
        pass  # 无可用平台统计时仍严格按用户总预算限制。
    else:
        try:
            cores = min(cores, len(psutil.Process().cpu_affinity()))
            budget = min(budget, max(128, int(psutil.virtual_memory().available // (2 * 1024 * 1024))))
        except (psutil.Error, OSError, AttributeError):
            pass  # 系统拒绝读取统计时按用户预算和逻辑核心数计算。
    mode = {"low": max(1, cores // 2), "balanced": max(2, cores - 1), "high": cores}.get(request.performance, 1)
    workers = min(16, cores, mode, max(1, (budget - 96) // 80))
    if total_bytes < 8 * 1024 * 1024:
        workers = 1
    cache_kib = max(8192, (budget - 96 - workers * 40) * 1024 // 2)
    return workers, cache_kib


def validate_storage(stage, state):
    """轻量校验所有必需分区存在；不在界面线程回滚数据库。"""
    storage = state.get("entry_storage")
    if storage is None:
        return
    if (not isinstance(storage, dict) or storage.get("kind") != "crc32-v1"
            or type(storage.get("shards")) is not int or not 2 <= storage["shards"] <= 16
            or storage.get("layout", "tagged-v1") not in ("tagged-v1", "membership-v1")
            or type(state.get("entry_epoch", 0)) is not int or state.get("entry_epoch", 0) < 0):
        raise ValueError("多进程去重进度格式无效；请取消旧任务后重新开始。")
    from .wordlist_operations import _plain_path
    for index in range(storage["shards"]):
        path = _plain_path(shard_path(stage, index))
        if not path.is_file():
            raise ValueError(f"多进程去重恢复文件丢失：{path}；请重新添加字典开始任务。")


class SerialEntries:
    """旧任务保持原事务库，不为启用多进程而废弃已保存的工作。"""

    workers = 1
    pids = ()
    cpu_seconds = 0.0

    def __init__(self, db):
        self.db = db

    def flush(self, batch, tag, wait=True):
        return batch.flush(self.db, tag)

    def drain(self):
        return 0

    def remove_source(self, tag):
        self.db.execute("DELETE FROM entries WHERE tag=?", (tag,))

    def prepare(self, state):
        pass

    def accept(self, state):
        pass

    def close(self):
        pass

    def rows(self, tag):
        return output_rows(self.db, tag)


def open_entries(db, stage, state, request, total_bytes, existing, membership=False,
                 recovery_progress=None, recovery_deadline=None, work_progress=None):
    """选择一次存储格式；继续任务只改变进程数，不改变分区映射。"""
    workers, cache_kib = resource_plan(request, total_bytes)
    fresh = not existing
    planned = dict(state)
    if "entry_storage" not in state:
        if existing or workers < 2:
            return SerialEntries(db)
        planned["entry_storage"] = {"kind": "crc32-v1", "shards": min(16, max(4, workers))}
        if membership:
            planned["entry_storage"]["layout"] = "membership-v1"
        planned["entry_epoch"] = 0
    else:
        validate_storage(stage, state)
    db.execute("PRAGMA cache_size=-2048")
    entries = ParallelEntries(stage, planned, workers, cache_kib, request.performance, fresh,
                              recovery_progress, recovery_deadline, work_progress)
    # 所有分区就绪后才发布布局；初始化中暂停不能保存一份缺分区的检查点。
    state["entry_storage"] = planned["entry_storage"]
    state["entry_epoch"] = planned["entry_epoch"]
    return entries
