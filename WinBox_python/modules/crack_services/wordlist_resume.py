"""去重恢复引擎：事务同时保存精确密码键与读取位置，原文件只读。"""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time

from . import wordlist_operations as engine
from .wordlist_encoding import BOMS, encoding_of, raw_records, validate_marked_output
from .wordlist_source_policy import skip_group, skipped_paths
from .wordlist_resume_store import EntryBatch
from .wordlist_entry_store import open_entries, validate_storage
from .wordlist_partition_files import has_json, read_json


_CHECKPOINT_SECONDS = 15 * 60.0


def checkpoint_path(request):
    """恢复目录只能是输出根目录下本功能的独占目录。"""
    parent = engine._plain_path(request.output_dir)
    stage = engine._plain_path(request.resume_dir)
    if stage.parent != parent or not re.fullmatch(r"\.wordlist-resume-[0-9a-f]{32}", stage.name):
        raise ValueError("恢复位置无效；请停止旧任务后重新开始。")
    return stage


def _same_request(saved, current):
    """资源预算不改变结果语义；继续时允许换预算和进程调度档位。"""
    if not isinstance(saved, dict):
        return False
    saved = dict(saved, save_removed=saved.get("save_removed", False))
    resources = {"memory_mb", "performance"}
    return {key: value for key, value in saved.items() if key not in resources} == {
        key: value for key, value in current.items() if key not in resources}


def discard_checkpoint(request):
    """仅清理校验过位置和标记的自有恢复目录，不触碰已发布结果。"""
    stage = checkpoint_path(request)
    if not stage.exists():
        return
    marker = stage / "owner.json"
    engine._plain_path(marker)
    saved = read_json(marker)
    if saved.get("owner") != stage.name:
        raise ValueError("恢复目录标记不匹配，未清理；请检查输出目录。")
    with _checkpoint_lock(stage):
        for path in stage.rglob("*"):
            engine._plain_path(path)
        for path in stage.iterdir():
            if path.name not in {"owner.json", "owner.recovery.json", "lock.sqlite", "lock.sqlite-journal"}:
                shutil.rmtree(path) if path.is_dir() else path.unlink()
        # 标记最后删除，清理失败时仍可识别自有目录并重试。
        marker.unlink(missing_ok=True)
        marker.with_suffix(".recovery.json").unlink(missing_ok=True)
    (stage / "lock.sqlite").unlink()
    stage.rmdir()


def inspect_checkpoint(request):
    """只读轻量摘要；崩溃事务回滚留给后台执行，不在界面线程恢复数据库。"""
    stage = checkpoint_path(request)
    marker = stage / "owner.json"
    if not stage.exists():
        return {"request": None, "current": 0, "total": 0}
    engine._plain_path(marker)
    try:
        saved = read_json(marker)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("暂停任务记录无法读取；请检查输出目录。") from exc
    if saved.get("owner") != stage.name or not isinstance(saved.get("request"), dict):
        raise ValueError("暂停任务记录不匹配；请检查输出目录。")
    if saved.get("backend") == "partition-v1":
        from .wordlist_partition_engine import inspect_partition
        return inspect_partition(stage, saved)
    if saved.get("backend") == "compare-v1":
        from .wordlist_compare_store import inspect_compare
        return inspect_compare(stage, saved)
    if saved.get("backend") == "filter-v1":
        from .wordlist_filter import inspect_filter
        return inspect_filter(stage, saved)
    database = engine._plain_path(stage / "progress.sqlite")
    if not database.is_file():
        return {"request": saved["request"], "current": 0, "total": 0}
    view = engine._plain_path(stage / "progress.json")
    if view.is_file():
        try:
            state = json.loads(view.read_text(encoding="utf-8"))
            if not isinstance(state, dict) or state.get("owner") != stage.name:
                raise ValueError("进度摘要标记不匹配")
            if any(type(state.get(key)) is not int or state[key] < 0 for key in ("source", "offset")):
                raise ValueError("进度摘要位置无效")
        except (OSError, ValueError):
            # 显示摘要不是去重事实来源；摘要坏了不能删除仍可能有效的事务库。
            return {"request": saved["request"], "current": 0, "total": 0, "pending_recovery": True}
    elif any((stage / ("progress.sqlite" + suffix)).exists() for suffix in ("-journal", "-wal")):
        # 兼容无轻量摘要的旧任务；不能只读打开热日志并因此误删有效进度。
        return {"request": saved["request"], "current": 0, "total": 0, "pending_recovery": True}
    else:
        try:
            with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as db:
                row = db.execute("SELECT value FROM state WHERE id=1").fetchone()
        except sqlite3.Error as exc:
            raise ValueError("暂停进度库无法读取；请检查输出目录。") from exc
        state = json.loads(row[0]) if row else {}
    validate_storage(stage, state)
    source, offset = int(state.get("source", 0) or 0), max(0, int(state.get("offset", 0) or 0))
    sources = saved.get("sources") if isinstance(saved.get("sources"), list) else []
    raw_items = state.get("items")
    if isinstance(raw_items, list):
        indices = [item[0] for item in raw_items
                   if isinstance(item, list) and len(item) == 2 and type(item[0]) is int
                   and 0 <= item[0] < len(sources)]
    else:
        indices = list(range(len(sources)))

    def source_size(index):
        item = sources[index] if 0 <= index < len(sources) else []
        signature = item[1] if isinstance(item, list) and len(item) == 2 else []
        return max(0, int(signature[2] or 0)) if isinstance(signature, list) and len(signature) >= 3 else 0

    total = sum(source_size(index) for index in indices)
    completed = sum(source_size(index) for index in indices[:max(0, min(source, len(indices)))])
    active_size = source_size(indices[source]) if 0 <= source < len(indices) else 0
    current = min(total, completed + min(offset, active_size))
    return {"request": saved["request"], "current": current, "total": total,
            "elapsed_seconds": state.get("elapsed", 0.0)}


@contextmanager
def _checkpoint_lock(stage):
    """持有进程级独占锁；进程意外退出时由系统释放，不遗留锁死状态。"""
    lock_path = engine._plain_path(stage / "lock.sqlite")
    engine._plain_path(str(lock_path) + "-journal")
    with closing(sqlite3.connect(str(lock_path), timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            raise ValueError("暂停数据正在被另一个任务使用，或无法访问；请关闭重复任务并检查目录权限。") from exc
        yield


def run_resumable(request, cancel, callback):
    """将数据库内部的合作中断还原为明确的暂停或超时原因。"""
    if request.operation == "filter":
        from .wordlist_filter import run_filter
        return run_filter(request, cancel, callback)
    if request.operation == "compare":
        from .wordlist_compare import run_compare
        return run_compare(request, cancel, callback)
    stage = checkpoint_path(request)
    marker = stage / "owner.json"
    if not has_json(marker) or read_json(marker).get("backend") == "partition-v1":
        from .wordlist_partition_engine import run_partitioned
        return run_partitioned(request, cancel, callback)
    started = time.monotonic()
    try:
        return _run_resumable(request, cancel, callback)
    except sqlite3.OperationalError:
        if cancel is not None and cancel.is_set():
            raise engine.WordlistCancelled("去重已停止，最近保存的进度保留。") from None
        if time.monotonic() - started >= request.timeout_seconds:
            raise TimeoutError("本次连续运行已到时限，最近保存的进度保留。") from None
        raise


def _run_resumable(request, cancel, callback):
    """以磁盘事务去重；取消、暂停或异常退出均保留最后提交的读取位置。"""
    control = engine._Control(request, cancel, callback)
    groups = engine._validate(request, control)
    if request.operation not in ("merge", "auto"):
        raise ValueError("当前处理方式不支持恢复，请选择合并去重或多文件自动去重。")
    stage = checkpoint_path(request)
    stage.parent.mkdir(parents=True, exist_ok=True)
    identity = json.loads(json.dumps(asdict(request)))
    signatures = [[str(path), list(signature)] for path, signature in groups[0]]
    marker = stage / "owner.json"
    if marker.is_file():
        engine._plain_path(marker)
        previous = json.loads(marker.read_text(encoding="utf-8"))
        old_sources = previous.get("sources", [])
        skipped = {row["path"] for row in control.skipped_sources}
        old_paths = {row[0] for row in old_sources}
        if (previous.get("owner") == stage.name and _same_request(previous.get("request"), identity)
                and old_sources != signatures
                and [row for row in old_sources if row[0] not in skipped]
                    == [row for row in signatures if row[0] in old_paths]):
            # 来源退出会改变跨文件去重的归属；不能沿用它留下的键或读取位置。
            # 仅重建已有所有权校验的恢复数据，不触碰已发布结果或来源。
            discard_checkpoint(request)
            control.recovery_note = "可用来源集合已变化，失效去重进度已重建，剩余有效文件重新计算。"
    if not stage.exists():
        stage.mkdir()
        with marker.open("x", encoding="utf-8") as stream:
            json.dump({"owner": stage.name, "request": identity, "sources": signatures}, stream)
            stream.flush()
            os.fsync(stream.fileno())
    engine._plain_path(marker)
    saved = json.loads(marker.read_text(encoding="utf-8"))
    if (saved.get("owner") != stage.name or saved.get("sources") != signatures
            or not _same_request(saved.get("request"), identity)):
        raise ValueError("原字典、处理设置或恢复文件已经变化，不能接着处理。请恢复原文件，或停止旧任务后重新开始。")
    database = engine._plain_path(stage / "progress.sqlite")
    ready = engine._plain_path(stage / "checkpoint.ready")
    if ready.exists() and not database.is_file():
        raise ValueError("暂停数据已丢失，不能继续；请停止旧任务后重新开始，原字典不受影响。")
    for suffix in ("-journal", "-wal", "-shm"):
        engine._plain_path(str(database) + suffix)
    with _checkpoint_lock(stage), closing(sqlite3.connect(str(database))) as db, ExitStack() as resources:
        if not marker.is_file():
            raise ValueError("暂停任务已被停止，不能继续；请重新开始。")
        db.set_progress_handler(lambda: int((cancel is not None and cancel.is_set())
                                           or time.monotonic() >= control.deadline), 10000)
        db.execute("PRAGMA synchronous=FULL")
        db.execute(f"PRAGMA cache_size=-{max(8192, request.memory_mb * 1024 // 2)}")
        db.execute("PRAGMA temp_store=FILE")
        db.execute("CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, value BLOB UNIQUE NOT NULL, tag INTEGER NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS entry_sources ON entries(tag)")
        db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)")
        row = db.execute("SELECT value FROM state WHERE id=1").fetchone()
        state = json.loads(row[0]) if row else dict(owner=stage.name, source=0, offset=0, line=0, elapsed=0,
            counts=dict(input_lines=0, output_lines=0, filtered_lines=0), items=None)
        if state.get("owner") != stage.name or (ready.exists() and not row):
            raise ValueError("暂停数据与本次任务不匹配；请停止旧任务后重新开始。")
        destination = stage.parent / ("wordlist-" + stage.name.removeprefix(".wordlist-resume-"))
        if "result" in state and destination.exists():
            engine._plain_path(destination)
            if list(engine._signature(destination.stat())[:2]) != state["result_identity"]:
                raise ValueError("结果目录身份变化，不能确认恢复结果；请检查输出目录。")
            return state["result"]
        if row and state.get("source_tracking") not in (1, 2):
            # 旧合并记录没有真实来源编号，无法安全撤销半个文件；仅重建自有索引。
            db.execute("DELETE FROM entries")
            state = dict(owner=stage.name, source=0, offset=0, line=0, elapsed=0,
                         counts=dict(input_lines=0, output_lines=0, filtered_lines=0), items=None)
            control.recovery_note = "旧进度已升级为按文件恢复，正在重新处理；原文件和已导出结果不受影响。"
        # 老策略已整份跳过的来源必须重读，才能找回错误行之后的正常密码。
        if row and state.get("source_tracking") == 1 and state.get("skipped_sources"):
            db.execute("DELETE FROM entries")
            state = dict(owner=stage.name, source=0, offset=0, line=0, elapsed=0,
                         counts=dict(input_lines=0, output_lines=0, filtered_lines=0), items=None)
            control.recovery_note = "旧任务曾整份跳过字典，已重新处理以保留错误行前后的正常内容。"
        state["source_tracking"] = 2
        control.line_issues = state.get("line_issues", {})
        for record in state.get("skipped_sources", []):
            control.skip_source(record["path"], record["reason"])
        control.source_aliases = {int(key): value for key, value in state.get("source_aliases", {}).items()}
        control.elapsed_before = state["elapsed"]
        entries = open_entries(db, stage, state, request, sum(item[1][2] for item in groups[0]), bool(row))
        resources.callback(entries.close)

        def commit():
            state["counts"]["output_lines"] += entries.drain()
            state["elapsed"] = control.elapsed_seconds
            state["skipped_sources"] = control.skipped_sources
            state["source_aliases"] = control.source_aliases
            state["line_issues"] = control.line_issues
            entries.prepare(state)
            db.execute("INSERT OR REPLACE INTO state VALUES (1, ?)", (json.dumps(state),))
            db.commit()
            entries.accept(state)
            # 数据库完整提交后才发布显示摘要；即使此处断电，旧摘要也只会略滞后。
            view = engine._plain_path(stage / "progress.json")
            pending_view = engine._plain_path(stage / "progress.json.tmp")
            with pending_view.open("w", encoding="utf-8") as view_stream:
                json.dump({key: state.get(key) for key in ("owner", "source", "offset", "items", "entry_storage", "entry_epoch", "elapsed")}, view_stream)
                view_stream.flush()
                os.fsync(view_stream.fileno())
            os.replace(pending_view, view)
            if not ready.exists():
                with ready.open("x", encoding="ascii") as marker_stream:
                    marker_stream.write(stage.name)
                    marker_stream.flush()
                    os.fsync(marker_stream.fileno())

        counts = state["counts"]
        counts.setdefault("skipped_lines", 0)
        if state["items"] is None:
            items = list(enumerate(groups[0]))
            if request.operation in ("auto", "merge"):
                prefer_large = bool(getattr(request, "dedup_prefer_large", True))
                items.sort(key=lambda entry: (-entry[1][1][2] if prefer_large else entry[1][1][2]))
            from .wordlist_sources import unique_sources
            representatives = unique_sources(items, control, counts)
            state["source_aliases"] = control.source_aliases
            state["items"] = [[index, multiplicity] for index, _, multiplicity in representatives]
            commit()
        last_commit = time.monotonic()
        def begin_read_eta():
            remaining = sum(groups[0][index][1][2]
                            for index, _ in state["items"][state["source"]:]) - state["offset"]
            control.begin_eta("去重中", remaining)

        begin_read_eta()
        eta_done = 0
        read_total = sum(groups[0][index][1][2] for index, _ in state["items"])
        read_done = sum(groups[0][index][1][2] for index, _ in state["items"][:state["source"]])
        while state["source"] < len(state["items"]):
            index, multiplicity = state["items"][state["source"]]
            item = groups[0][index]
            control.milestone("source_started", source=str(item[0]), ordinal=state["source"] + 1,
                              total=len(state["items"]))
            state.setdefault("source_baseline", counts.copy())
            batch = EntryBatch(request.memory_mb, entries.workers)
            last_flush = time.monotonic()
            source_offset = state["offset"]
            source_missing = False
            try:
                if not state["offset"]:
                    with engine._source(item) as source:
                        state["offset"] = len(encoding_of(source)[0])
                with closing(raw_records(item, control, state["offset"])) as records:
                    while True:
                        # 只捕获来源读取及字符过滤错误，写库/写结果错误必须上报。
                        try:
                            key, raw = next(records)
                        except StopIteration:
                            break
                        control.check()
                        state["line"] += 1
                        state["offset"] += len(raw)
                        counts["input_lines"] += multiplicity
                        if engine._accept_record(key, request, item[0], state["line"], control, counts, multiplicity):
                            batch.add(key)
                        now = time.monotonic()
                        if batch.full or state["line"] % batch.max_records == 0 or now - last_flush >= 0.75:
                            counts["output_lines"] += entries.flush(batch, index, wait=False)
                            now = time.monotonic()
                            last_flush = now
                            if now - last_commit >= _CHECKPOINT_SECONDS:
                                commit()
                                last_commit = time.monotonic()
                            control.report("去重中", read_done + state["offset"], read_total,
                                           f"整批去重进度；{entries.workers} 个工作进程；正在处理第 {state['source'] + 1}/{len(state['items'])} 个文件：{item[0].name}；累计已读取 {counts['input_lines']} 行，已确认保留 {counts['output_lines']} 行。",
                                           eta_current=eta_done + state["offset"] - source_offset)
                counts["output_lines"] += entries.flush(batch, index)
            except (engine.WordlistCancelled, TimeoutError):
                # 合作暂停发生在读取边界；先落盘已处理批次与同一偏移，再交回取消。
                # SQL 内部已中断的事务不走此分支，仍由外层回退到上次已提交检查点。
                db.set_progress_handler(None, 0)
                counts["output_lines"] += entries.flush(batch, index)
                commit()
                raise
            except engine.WordlistSourceMissing as exc:
                source_missing = True
                entries.remove_source(index)
                counts.clear()
                counts.update(state["source_baseline"])
                control.line_issues.pop(str(item[0]), None)
                _, retries = skip_group(index, groups[0], control, counts, exc)
                position = state["source"] + 1
                state["items"][position:position] = [[source, multiple] for source, _, multiple in retries]
            baseline = state.pop("source_baseline", None)
            completed_lines = state["line"]
            eta_done += state["offset"] - source_offset
            read_done += item[1][2]
            state.update(source=state["source"] + 1, offset=0, line=0)
            commit()
            if not source_missing and control.callback is not None:
                # 此事件不参与实时进度节流；所有分区与总检查点提交成功后才发布。
                control.callback(dict(phase="去重中", current=read_done, total=read_total,
                    detail=f"整批去重：已完成第 {state['source']}/{len(state['items'])} 个文件，进度已保存；结果稍后统一写出。",
                    source_result=dict(event="dedup_committed", source_index=index,
                    source=str(item[0]), ordinal=state["source"], total=len(state["items"]),
                    lines=completed_lines, kept=counts["output_lines"] - baseline["output_lines"])))
            if source_missing:
                read_total = sum(groups[0][source][1][2] for source, _ in state["items"])
                begin_read_eta()
                eta_done = 0

        entries.close()
        output = engine._plain_path(stage / "result")
        output.mkdir(exist_ok=True)
        names = ([Path("合并字典.txt")] if request.operation == "merge" and len(groups[0]) > 1
                 else [item[0] for item in groups[0]])
        files = engine._dedup_output_paths(output, names)
        skipped = skipped_paths(control)
        tagged_files = ([(tag, path) for tag, path in enumerate(files) if str(groups[0][tag][0]) not in skipped]
                        if request.operation == "auto" else
                        [(None, path) for path in files] if any(str(item[0]) not in skipped for item in groups[0]) else [])
        retained = {path for _, path in tagged_files}
        for path in files:
            if path not in retained:
                engine._plain_path(path)
                path.unlink(missing_ok=True)
        files = [path for _, path in tagged_files]
        written = 0
        control.begin_eta("保存结果", counts["output_lines"])
        for tag, path in tagged_files:
            engine._plain_path(path)
            marked = False
            with path.open("wb") as stream, closing(entries.rows(tag)) as rows:
                first = True
                for key in rows:
                    control.check()
                    if first and any(key.startswith(bom) for bom, _, _ in BOMS):
                        stream.write(engine._UTF8_BOM)
                        marked = True
                    first = False
                    stream.write(key + (b"\r\n" if key.endswith(b"\r") else b"\n"))
                    written += 1
                    if written % EntryBatch.MAX_RECORDS == 0:
                        control.report("保存结果", written, counts["output_lines"], "去重进度已保存；中断后可以重新生成结果文件。",
                                       eta_current=written)
                stream.flush()
                os.fsync(stream.fileno())
            if marked:
                validate_marked_output(path, control)
        for item in groups[0]:
            if str(item[0]) in skipped:
                continue
            control.check()
            with engine._source(item):
                pass
        counts["duplicate_lines"] = counts["input_lines"] - counts["filtered_lines"] - counts["output_lines"] - counts.get("skipped_lines", 0)
        result = dict(counts, output_dir=str(destination), files=[str(destination / path.name) for path in files],
                      removed_lines=counts["input_lines"] - counts["output_lines"],
                      elapsed_seconds=control.elapsed_seconds,
                      input_bytes=sum(item[1][2] for item in groups[0]),
                      dedup_workers=entries.workers, dedup_worker_pids=list(entries.pids),
                      dedup_cpu_seconds=entries.cpu_seconds)
        if control.skipped_sources:
            result["skipped_sources"] = control.skipped_sources
        if control.line_issues:
            result["line_issues"] = control.line_issues
        if control.recovery_note:
            result["recovery_note"] = control.recovery_note
        state.update(result=result, result_identity=list(engine._signature(output.stat())[:2]))
        commit()
        control.report("完成", written, written, "结果已准备完成。")
        control.check()
        output.rename(destination)
        return result
