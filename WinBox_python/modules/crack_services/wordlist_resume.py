"""去重恢复引擎：事务同时保存精确密码键与读取位置，原文件只读。"""

from contextlib import closing, contextmanager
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


def checkpoint_path(request):
    """恢复目录只能是输出根目录下本功能的独占目录。"""
    parent = engine._plain_path(request.output_dir)
    stage = engine._plain_path(request.resume_dir)
    if stage.parent != parent or not re.fullmatch(r"\.wordlist-resume-[0-9a-f]{32}", stage.name):
        raise ValueError("恢复位置无效；请停止旧任务后重新开始。")
    return stage


def discard_checkpoint(request):
    """仅清理校验过位置和标记的自有恢复目录，不触碰已发布结果。"""
    stage = checkpoint_path(request)
    if not stage.exists():
        return
    marker = stage / "owner.json"
    engine._plain_path(marker)
    saved = json.loads(marker.read_text(encoding="utf-8"))
    if saved.get("owner") != stage.name:
        raise ValueError("恢复目录标记不匹配，未清理；请检查输出目录。")
    with _checkpoint_lock(stage):
        for path in stage.rglob("*"):
            engine._plain_path(path)
        for path in stage.iterdir():
            if path.name not in {"owner.json", "lock.sqlite", "lock.sqlite-journal"}:
                shutil.rmtree(path) if path.is_dir() else path.unlink()
        # 标记最后删除，清理失败时仍可识别自有目录并重试。
        marker.unlink()
    (stage / "lock.sqlite").unlink()
    stage.rmdir()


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
    if not stage.exists():
        stage.mkdir()
        with marker.open("x", encoding="utf-8") as stream:
            json.dump({"owner": stage.name, "request": identity, "sources": signatures}, stream)
            stream.flush()
            os.fsync(stream.fileno())
    engine._plain_path(marker)
    saved = json.loads(marker.read_text(encoding="utf-8"))
    if saved != {"owner": stage.name, "request": identity, "sources": signatures}:
        raise ValueError("原字典、处理设置或恢复文件已经变化，不能接着处理。请恢复原文件，或停止旧任务后重新开始。")
    database = engine._plain_path(stage / "progress.sqlite")
    ready = engine._plain_path(stage / "checkpoint.ready")
    if ready.exists() and not database.is_file():
        raise ValueError("暂停数据已丢失，不能继续；请停止旧任务后重新开始，原字典不受影响。")
    for suffix in ("-journal", "-wal", "-shm"):
        engine._plain_path(str(database) + suffix)
    with _checkpoint_lock(stage), closing(sqlite3.connect(str(database))) as db:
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
        previous_elapsed = state["elapsed"]

        def commit():
            state["elapsed"] = previous_elapsed + time.monotonic() - control.started
            db.execute("INSERT OR REPLACE INTO state VALUES (1, ?)", (json.dumps(state),))
            db.commit()
            if not ready.exists():
                with ready.open("x", encoding="ascii") as marker_stream:
                    marker_stream.write(stage.name)
                    marker_stream.flush()
                    os.fsync(marker_stream.fileno())

        counts = state["counts"]
        if state["items"] is None:
            items = list(enumerate(groups[0]))
            if request.operation == "auto":
                items.sort(key=lambda entry: -entry[1][1][2])
            from .wordlist_sources import unique_sources
            representatives = unique_sources(items, control, counts)
            state["items"] = [[index, multiplicity] for index, _, multiplicity in representatives]
            commit()
        last_commit = time.monotonic()
        while state["source"] < len(state["items"]):
            index, multiplicity = state["items"][state["source"]]
            item = groups[0][index]
            if not state["offset"]:
                with engine._source(item) as source:
                    state["offset"] = len(encoding_of(source)[0])
            with closing(raw_records(item, control, state["offset"])) as records:
                for key, raw in records:
                    control.check()
                    state["line"] += 1
                    state["offset"] += len(raw)
                    counts["input_lines"] += multiplicity
                    if (request.filter_length or request.filter_chinese) and engine._filtered(key, request, item[0], state["line"]):
                        counts["filtered_lines"] += multiplicity
                    else:
                        inserted = db.execute("INSERT OR IGNORE INTO entries(value, tag) VALUES (?, ?)",
                                              (key, index if request.operation == "auto" else 0)).rowcount
                        counts["output_lines"] += inserted
                    if state["line"] % 4096 == 0 or time.monotonic() - last_commit >= 1:
                        commit()
                        last_commit = time.monotonic()
                    control.report("去重中", state["offset"], item[1][2],
                                   f"第 {state['source'] + 1}/{len(state['items'])} 个文件；已读取 {counts['input_lines']} 行，保留 {counts['output_lines']} 行。进度自动保存。")
            state.update(source=state["source"] + 1, offset=0, line=0)
            commit()

        destination = stage.parent / ("wordlist-" + stage.name.removeprefix(".wordlist-resume-"))
        if "result" in state and destination.exists():
            engine._plain_path(destination)
            if list(engine._signature(destination.stat())[:2]) != state["result_identity"]:
                raise ValueError("结果目录身份变化，不能确认恢复结果；请检查输出目录。")
            return state["result"]
        output = engine._plain_path(stage / "result")
        output.mkdir(exist_ok=True)
        names = ([Path("合并字典.txt")] if request.operation == "merge" and len(groups[0]) > 1
                 else [item[0] for item in groups[0]])
        files = engine._dedup_output_paths(output, names)
        # 首行优先使用不含编码头的密码，与原去重输出的无损规则相同。
        prefix_tests = " OR ".join(f"substr(value,1,{len(bom)})=X'{bom.hex()}'" for bom, _, _ in BOMS)
        written = 0
        for tag, path in enumerate(files):
            engine._plain_path(path)
            marked = False
            with path.open("wb") as stream:
                first = True
                for (key,) in db.execute(f"SELECT value FROM entries WHERE tag=? ORDER BY ({prefix_tests}), id", (tag,)):
                    control.check()
                    if first and any(key.startswith(bom) for bom, _, _ in BOMS):
                        stream.write(engine._UTF8_BOM)
                        marked = True
                    first = False
                    stream.write(key + (b"\r\n" if key.endswith(b"\r") else b"\n"))
                    written += 1
                    control.report("保存结果", written, counts["output_lines"], "去重进度已保存；中断后可以重新生成结果文件。")
                stream.flush()
                os.fsync(stream.fileno())
            if marked:
                validate_marked_output(path, control)
        for item in groups[0]:
            control.check()
            with engine._source(item):
                pass
        counts["duplicate_lines"] = counts["input_lines"] - counts["filtered_lines"] - counts["output_lines"]
        result = dict(counts, output_dir=str(destination), files=[str(destination / path.name) for path in files],
                      removed_lines=counts["input_lines"] - counts["output_lines"],
                      elapsed_seconds=previous_elapsed + time.monotonic() - control.started,
                      input_bytes=sum(item[1][2] for item in groups[0]))
        state.update(result=result, result_identity=list(engine._signature(output.stat())[:2]))
        commit()
        control.report("完成", written, written, "结果已准备完成。")
        control.check()
        output.rename(destination)
        return result
