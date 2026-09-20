"""对比去重事务存储；索引、读取位置、输出长度在同一检查点提交。"""

from contextlib import closing
import json
import os
import sqlite3
import time

from . import wordlist_operations as engine
from .atomic_json import AtomicJsonSnapshots
from .wordlist_compare_output import CompareAudit, audit_names, output_names
from .wordlist_partition_files import atomic_json, has_json, read_json, safe
from .wordlist_work_activity import SqlActivity

CHECKPOINT_SECONDS = 15 * 60.0


def line_statistics(state):
    """目标行单独计数，参考行不混入目标的保留或过滤统计。"""
    return dict(input_lines=state["counts"]["input_lines"],
                kept_lines=state["counts"]["output_lines"],
                filtered_lines=state["counts"].get("filtered_lines", 0),
                kept_scope="final" if state["phase"] == "ready" else "provisional")


def progress_value(state):
    if state["phase"] == "checking":
        return 0
    if state["phase"] == "ready":
        return 10000
    return 1000 + min(8999, state["read_bytes"] * 9000 // max(1, state["read_total"]))


def inspect_compare(stage, owner):
    """界面只读小型摘要；热日志回滚和输出尾部截断由后台执行。"""
    database = safe(stage, "compare.sqlite")
    if owner.get("initialized") and not database.is_file():
        raise ValueError("对比去重进度库已丢失；请取消旧任务后重新开始，原字典未修改。")
    summary = safe(stage, "compare.json")
    if not has_json(summary):
        return dict(request=owner["request"], current=0, total=10000, pending_recovery=True)
    try:
        state = read_json(summary)
        if state.get("owner") != stage.name or state.get("phase") not in ("checking", "read", "ready"):
            raise ValueError("对比去重摘要损坏")
        return dict(request=owner["request"], current=progress_value(state), total=10000,
                    elapsed_seconds=state.get("elapsed", 0.0), line_statistics=line_statistics(state),
                    pending_recovery=True)
    except (OSError, ValueError, KeyError, TypeError):
        # 显示副本坏了不代表事务库损坏，不能因此自动删除仍有效的进度。
        return dict(request=owner["request"], current=0, total=10000, pending_recovery=True)


class CompareStore:
    """有界 SQLite 缓存和精确 BLOB 索引；不把摘要当作密码相等的证据。"""

    def __init__(self, stage, request, control, owner):
        self.stage, self.control = stage, control
        self.entries = None
        self.audit = None
        self.save_removed = request.save_removed
        self.activity = SqlActivity(getattr(control.event, "report_activity", None))
        database = safe(stage, "compare.sqlite")
        for suffix in ("-journal", "-wal", "-shm"):
            safe(stage, "compare.sqlite" + suffix)
        if owner.get("initialized") and not database.is_file():
            raise ValueError("对比去重进度库已丢失，不能沿用旧进度。")
        self.db = sqlite3.connect(str(database), timeout=1)
        try:
            self.db.set_progress_handler(self.activity.progress, 10000)
            self.db.execute("PRAGMA journal_mode=DELETE")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA temp_store=FILE")
            cache_kib = min(512 * 1024, request.memory_mb * 1024 // 2)
            self.db.execute(f"PRAGMA cache_size=-{cache_kib}")
            if not owner.get("initialized"):
                self.db.execute("CREATE TABLE IF NOT EXISTS entries(value BLOB PRIMARY KEY) WITHOUT ROWID")
                self.db.execute("CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
                state = dict(owner=stage.name, phase="checking", source=0, offset=0, line=0,
                             read_bytes=0, read_total=0, plan=[], names={}, sizes={}, elapsed=0.0,
                             counts=dict(input_lines=0, output_lines=0, filtered_lines=0,
                                         skipped_lines=0, reference_lines=0, reference_skipped_lines=0,
                                         hashed_input_bytes=0, verified_input_bytes=0,
                                         duplicate_files=0, skipped_input_bytes=0),
                             hashes={}, equal_pairs={}, duplicate_sources=[], line_issues={})
                self.db.execute("INSERT OR IGNORE INTO state VALUES (1, ?)", (json.dumps(state),))
                self.db.commit()
                owner = dict(owner, initialized=True)
                atomic_json(stage / "owner.json", owner)
            row = self.db.execute("SELECT value FROM state WHERE id=1").fetchone()
            if row is None:
                raise ValueError("对比去重事务记录已丢失。")
            self.state = json.loads(row[0])
            if self.state.get("owner") != stage.name:
                raise ValueError("对比去重事务不属于当前任务。")
            self.control.elapsed_before = self.state["elapsed"]
            self.control.line_issues = self.state["line_issues"]
            self.control.line_statistics = lambda: line_statistics(self.state)
            if "entry_storage" in self.state:
                self.configure_entries(request, self.state["read_total"], existing=True)
            self.last_checkpoint = time.monotonic()
            self.db.execute("BEGIN")
        except BaseException:
            self.close()
            raise

    def configure_entries(self, request, total_bytes, existing=False):
        """新任务按规模选择并行索引；已有单库任务保持原格式继续。"""
        from .wordlist_entry_store import open_entries
        ready = set()

        def recovery_progress(value):
            self.activity.advance(force=True)
            self.control.check()
            if value["phase"] == "ready":
                ready.add(value["shard"])
            action = {"opening": "正在打开并校验分区", "rollback": "正在撤回未确认的数据",
                      "ready": "分区已就绪"}[value["phase"]]
            shards = value["total"]
            self.control.report("恢复去重进度" if existing else "准备去重索引",
                progress_value(self.state), 10000,
                f"已就绪 {len(ready)}/{shards} 个分区；{action}（{value['shard'] + 1}/{shards}）。"
                "恢复完成前保留原检查点，不重新读取已提交进度对应的内容。")

        entries = open_entries(self.db, self.stage, self.state, request, total_bytes, existing,
                               membership=True, recovery_progress=recovery_progress,
                               recovery_deadline=self.control.deadline,
                               work_progress=lambda value: self.activity.advance(force=True))
        if "entry_storage" in self.state:
            self.entries = entries

    @property
    def workers(self):
        return self.entries.workers if self.entries is not None else 1

    def close(self):
        """未提交的索引回滚；对应输出尾部在下次恢复时按已提交长度截断。"""
        try:
            try:
                if self.audit is not None:
                    self.audit.close()
            finally:
                if self.entries is not None:
                    self.entries.close()
        finally:
            self.db.close()

    def checkpoint(self, output=None, name=None):
        """先同步输出，再提交索引及长度；绝不让已提交索引指向未刷盘输出。"""
        if output is not None:
            output.flush()
            self.activity.advance(force=True)
            os.fsync(output.fileno())
            self.activity.advance(force=True)
            self.state["sizes"][name] = output.tell()
        if self.audit is not None:
            self.state["sizes"].update(self.audit.sync())
            self.activity.advance(force=True)
        if self.entries is not None:
            self.entries.prepare(self.state)
        self.state["elapsed"] = self.control.elapsed_seconds
        self.db.execute("UPDATE state SET value=? WHERE id=1",
                        (json.dumps(self.state, ensure_ascii=True),))
        self.db.commit()
        self.activity.advance(force=True)
        if self.entries is not None:
            self.entries.accept(self.state)
        # 摘要仅供显示；后台恢复永远从事务记录读取。
        summary = safe(self.stage, "compare.json")
        safe(self.stage, "compare.recovery.json")
        snapshots = AtomicJsonSnapshots(summary, dict, label="对比进度摘要")
        try:
            snapshots.load()
        except ValueError:
            self.control.recovery_note = "显示摘要损坏，已从完整事务记录重建；判重及输出进度未丢失。"
        snapshots.save(self.state)
        self.activity.advance(force=True)
        self.db.execute("BEGIN")
        self.last_checkpoint = time.monotonic()

    def due(self):
        return time.monotonic() - self.last_checkpoint >= CHECKPOINT_SECONDS

    def restore_outputs(self):
        """死机留下的未提交追加字节回退到同一事务边界，不追加重复数据。"""
        result = safe(self.stage, "result")
        result.mkdir(exist_ok=True)
        planned = output_names(self.state)
        for name in planned:
            path = safe(result, name)
            size = self.state["sizes"].get(name, 0)
            if not path.exists():
                if name in self.state["sizes"]:
                    raise ValueError(f"对比结果临时文件已丢失：{path}；请取消任务后重新开始。")
                continue
            if path.stat().st_size < size:
                raise ValueError(f"对比结果临时文件不完整：{path}；不能继续。")
            with path.open("r+b") as stream:
                stream.truncate(size)
                stream.flush()
                os.fsync(stream.fileno())
                self.activity.advance(force=True)
        if self.save_removed:
            if self.state.get("audit_names") != audit_names(self.state["names"]):
                raise ValueError("对比核对文件名单缺失或变化，不能继续旧任务。")
            self.audit = CompareAudit(result, self.state)

    def insert(self, keys):
        """小批量排序提升索引局部性；工作内存不随字典总量增长。"""
        if self.entries is not None:
            from .wordlist_resume_store import EntryBatch
            batch = EntryBatch(16)
            for key in keys:
                batch.add(key)
            self.entries.flush(batch, 0)
            return
        self.db.executemany("INSERT OR IGNORE INTO entries(value) VALUES (?)",
                            ((key,) for key in sorted(set(keys))))

    def matching(self, keys, remember=False):
        """分块参数查询；仅返回本批完整字节命中的密码，避免逐行数据库往返。"""
        if self.entries is not None:
            return self.entries.matching(keys, remember)
        unique = list(set(keys))
        found = set()
        for start in range(0, len(unique), 256):
            chunk = unique[start:start + 256]
            marks = ",".join("?" for _ in chunk)
            found.update(row[0] for row in self.db.execute(
                f"SELECT value FROM entries WHERE value IN ({marks})", chunk))
        if remember:
            self.insert(unique)
        return found
