"""有界多进程判重池；分区提交先于总进度，恢复时撤回未确认的世代。"""

from contextlib import closing
import multiprocessing
from multiprocessing.connection import wait
import sqlite3
import time
import zlib

from .wordlist_encoding import BOMS
from .wordlist_parallel_worker import shard_path, writer_main

_RESPONSE_TIMEOUT = 120.0


class ParallelEntries:
    """保持来源处理顺序，批内分区并行；所有子进程共享任务的内存预算。"""

    def __init__(self, stage, state, workers, cache_kib, performance, fresh=False,
                 recovery_progress=None, recovery_deadline=None, work_progress=None):
        self.stage, self.state = stage, state
        self.shards = state["entry_storage"]["shards"]
        self.workers = min(workers, self.shards)
        self.epoch = state.get("entry_epoch", 0)
        self.invalid = set(state.get("entry_invalid", []))
        self.children = []
        self.pending = []
        self.pids, self.cpu_seconds = [], 0.0
        self.closed = False
        ctx = multiprocessing.get_context("spawn")
        self._stop = ctx.RawValue("b", 0)
        self._recovery_progress = recovery_progress
        self._recovery_deadline = recovery_deadline
        self._work_progress = work_progress
        try:
            for worker in range(self.workers):
                parent, child = ctx.Pipe()
                process = ctx.Process(target=writer_main, args=(child, stage,
                    list(range(worker, self.shards, self.workers)), self.epoch,
                    sorted(self.invalid), cache_kib // self.workers, fresh, performance,
                    state["entry_storage"].get("layout", "tagged-v1"), self._stop))
                try:
                    process.start()
                except BaseException:
                    parent.close()
                    child.close()
                    raise
                child.close()
                self.children.append((process, parent))
            self.pids = self._receive(range(self.workers), recovering=True)
        except BaseException:
            self.close()
            raise

    def _receive(self, indices, *, recovering=False):
        """同时监督响应和退出句柄，错误不能被误认为一个空的成功批次。"""
        pending = set(indices)
        replies = {}
        deadlines = dict.fromkeys(pending, time.monotonic() + _RESPONSE_TIMEOUT)
        activity = {}
        while pending:
            deadline = min(deadlines[index] for index in pending)
            if recovering and self._recovery_deadline is not None:
                deadline = min(deadline, self._recovery_deadline)
            handles = [handle for index in pending for handle in
                       (self.children[index][1], self.children[index][0].sentinel)]
            remaining = deadline - time.monotonic()
            ready = wait(handles, remaining) if remaining > 0 else []
            if not ready:
                if recovering:
                    raise RuntimeError("去重分区恢复无响应或超过任务期限，最近成功保存的进度保留。")
                raise RuntimeError("去重分区响应超时，最近成功保存的进度保留。")
            for index in tuple(pending):
                process, pipe = self.children[index]
                if pipe in ready:
                    try:
                        ok, value = pipe.recv()
                    except (EOFError, OSError) as exc:
                        raise RuntimeError("去重分区意外退出，最近成功保存的进度保留。") from exc
                    if ok is None:
                        token = (value["shard"], value["phase"], value["steps"])
                        if token != activity.get(index):
                            activity[index] = token
                            # 只认可分区切换或实际 SQLite 工作推进；一个进程不能替另一个续期。
                            deadlines[index] = time.monotonic() + _RESPONSE_TIMEOUT
                            callback = (self._recovery_progress if recovering else self._work_progress)
                            if callback is not None:
                                callback(dict(value, total=self.shards))
                        continue
                    if not ok:
                        raise RuntimeError(f"去重分区失败：{value}")
                    replies[index] = value
                    pending.remove(index)
                elif process.sentinel in ready:
                    raise RuntimeError(f"去重分区意外退出（{process.exitcode}），最近成功保存的进度保留。")
        return [replies[index] for index in sorted(replies)]

    def _broadcast(self, command, payload):
        for _, pipe in self.children:
            pipe.send((command, payload))
        return self._receive(range(self.workers))

    def drain(self):
        """回收唯一在途批次；只有确认的数量才能推进总检查点。"""
        replies = self._receive(self.pending)
        self.pending = []
        self.cpu_seconds += sum(reply[1] for reply in replies)
        return sum(reply[0] for reply in replies)

    def flush(self, batch, tag, wait=True):
        inserted = self.drain()
        if not batch.keys:
            return inserted
        groups = [{} for _ in range(self.workers)]
        for key in batch.keys:
            shard = zlib.crc32(key) % self.shards
            groups[shard % self.workers].setdefault(shard, []).append(key)
        active = []
        for index, group in enumerate(groups):
            if group:
                self.children[index][1].send(("insert", (tag, group)))
                active.append(index)
        self.pending = active
        batch.keys.clear()
        batch.bytes = 0
        return inserted + (self.drain() if wait else 0)

    def matching(self, keys, remember=False):
        """并行查询完整字节；可将本批剩余候选纳入后续目标的判重索引。"""
        self.drain()
        groups = [{} for _ in range(self.workers)]
        for key in set(keys):
            shard = zlib.crc32(key) % self.shards
            groups[shard % self.workers].setdefault(shard, []).append(key)
        active = []
        for index, group in enumerate(groups):
            if group:
                self.children[index][1].send(("match", (remember, group)))
                active.append(index)
        replies = self._receive(active)
        self.cpu_seconds += sum(reply[1] for reply in replies)
        return {key for reply in replies for key in reply[0]}

    def remove_source(self, tag):
        # 删除先记在总检查点中，避免分区先删成功而总进度仍停在旧来源。
        self.drain()
        self.invalid.add(tag)

    def prepare(self, state):
        if not self.closed:
            if self.pending:
                raise RuntimeError("去重批次尚未确认，不能推进总检查点。")
            self._broadcast("prepare", self.epoch + 1)
            state["entry_epoch"] = self.epoch + 1
            state["entry_invalid"] = sorted(self.invalid)

    def accept(self, state):
        if not self.closed:
            self._broadcast("accept", (state["entry_epoch"], sorted(self.invalid)))
            self.epoch = state["entry_epoch"]

    def close(self):
        """退出仅回收本池创建的进程；异常路径不提交任何未确认的数据。"""
        if self.closed:
            return
        self.closed = True
        self._stop.value = 1
        for process, pipe in self.children:
            if process.is_alive():
                try:
                    pipe.send(("close", None))
                except (BrokenPipeError, EOFError, OSError):
                    pass  # 已退出的进程无需再发送退出命令。
        deadline = time.monotonic() + 5
        for process, pipe in self.children:
            process.join(max(0, deadline - time.monotonic()))
            if process.is_alive():
                process.terminate()
            pipe.close()
        for process, _ in self.children:
            process.join(5)
            if process.is_alive():
                raise RuntimeError("去重分区未能退出，暂不能删除该任务的临时数据。")
            process.close()

    def rows(self, tag):
        """关闭写入后逐分区流式导出；首行跨分区避开 BOM 歧义。"""
        self.close()
        where, params = ("tag=? AND ", (tag,)) if tag is not None else ("", ())
        prefix = " OR ".join(f"substr(value,1,{len(bom)})=X'{bom.hex()}'" for bom, _, _ in BOMS)
        def open_readonly(shard):
            return sqlite3.connect(shard_path(self.stage, shard).as_uri() + "?mode=ro", uri=True)

        first_shard, excluded = -1, -1
        for shard in range(self.shards):
            with closing(open_readonly(shard)) as db:
                db.execute("PRAGMA cache_size=-1024")
                first = db.execute(f"SELECT id,value FROM entries WHERE {where}NOT ({prefix}) ORDER BY id LIMIT 1", params).fetchone()
            if first is not None:
                first_shard, excluded = shard, first[0]
                yield first[1]
                break
        for shard in range(self.shards):
            with closing(open_readonly(shard)) as db:
                db.execute("PRAGMA cache_size=-1024")
                for (value,) in db.execute(f"SELECT value FROM entries WHERE {where}id != ? ORDER BY id",
                                          (*params, excluded if shard == first_shard else -1)):
                    yield value
