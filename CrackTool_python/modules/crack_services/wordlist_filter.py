"""独立字典过滤：保序流式输出，不建立去重索引，检查点与输出字节同步提交。"""

from contextlib import closing
from dataclasses import asdict
import json
import os
import time

from . import wordlist_operations as engine
from .wordlist_encoding import BOMS, encoding_of, raw_records, validate_marked_output
from .wordlist_partition_files import AppendFiles, atomic_json, has_json, read_json, restore_lengths, safe

CHECKPOINT_SECONDS = 15 * 60.0
_BATCH_ROWS = 4096


def line_statistics(state):
    """读取、保留和规则过滤计数均来自本次任务，不重新扫描文件。"""
    counts = state["counts"]
    return dict(input_lines=counts["input_lines"], kept_lines=counts["output_lines"],
                filtered_lines=counts["filtered_lines"], kept_scope="final")


def inspect_filter(stage, owner):
    """界面只读已提交的小型快照；输出回滚在后台继续时执行。"""
    state = owner.get("state")
    if not isinstance(state, dict) or state.get("phase") not in ("read", "ready"):
        raise ValueError("字典过滤进度损坏；请取消旧任务后重新开始。")
    try:
        if any(type(state[key]) is not int or state[key] < 0
               for key in ("source", "offset", "line", "read_bytes", "read_total")):
            raise ValueError("读取位置无效")
        if state["read_bytes"] > state["read_total"] or state["source"] > len(state["names"]):
            raise ValueError("读取位置超出任务范围")
        if any(type(state["counts"][key]) is not int or state["counts"][key] < 0
               for key in ("input_lines", "output_lines", "filtered_lines", "skipped_lines")):
            raise ValueError("行数统计无效")
        if not isinstance(state["sizes"], dict) or not isinstance(state["audit_names"], dict):
            raise ValueError("输出名单无效")
        return dict(request=owner["request"], current=state["read_bytes"],
                    total=max(1, state["read_total"]), elapsed_seconds=state["elapsed"],
                    line_statistics=line_statistics(state))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("字典过滤进度不完整；请取消旧任务后重新开始。") from exc


class FilterStore:
    """复用有界追加流与主备原子快照；不存储密码索引或整文件内容。"""

    def __init__(self, stage, owner, control):
        self.stage, self.owner, self.control = stage, owner, control
        self.state = owner["state"]
        self.output = None
        self.last_checkpoint = time.monotonic()
        control.elapsed_before = self.state["elapsed"]
        control.line_issues = self.state["line_issues"]
        control.skipped_sources = self.state["skipped_sources"]
        control.line_statistics = lambda: line_statistics(self.state)

    def restore(self):
        """撤回上次检查点以后追加的字节；缺失的已提交内容不能伪造。"""
        root = safe(self.stage, "result")
        restore_lengths(root, self.state["sizes"])
        self.output = AppendFiles(root, self.state["sizes"], maximum=2)

    def checkpoint(self):
        """先同步结果与可选过滤文件，再原子提交相同边界的偏移和统计。"""
        if self.output is not None:
            self.state["sizes"] = self.output.sync()
        self.state["elapsed"] = self.control.elapsed_seconds
        atomic_json(self.stage / "owner.json", self.owner)
        self.last_checkpoint = time.monotonic()

    def due(self):
        return time.monotonic() - self.last_checkpoint >= CHECKPOINT_SECONDS

    def close(self):
        if self.output is not None:
            self.output.close()


def _flush_batch(batch, item, request, store, name, bom):
    """按完整行过滤；成功追加后才推进偏移，重复行及原始换行均保留。"""
    state, control = store.state, store.control
    counts = state["counts"]
    kept, removed = bytearray(), bytearray()
    kept_count = 0
    audit_name = state["audit_names"].get(name)
    for number, (key, raw) in enumerate(batch, state["line"] + 1):
        if engine._accept_record(key, request, item[0], number, control, counts):
            if (not bom and not kept and not store.output.sizes[name]
                    and any(raw.startswith(marker) for marker, _, _ in BOMS)):
                kept.extend(engine._UTF8_BOM)
                if name not in state["marked_outputs"]:
                    state["marked_outputs"].append(name)
            kept.extend(raw)
            kept_count += 1
        elif audit_name is not None:
            removed.extend(raw)
    if kept:
        store.output.append(name, kept)
    if removed:
        if not store.output.sizes[audit_name]:
            store.output.append(audit_name, bom)
        store.output.append(audit_name, removed)
    consumed = sum(len(raw) for _, raw in batch)
    state["offset"] += consumed
    state["read_bytes"] += consumed
    state["line"] += len(batch)
    counts["input_lines"] += len(batch)
    counts["output_lines"] += kept_count


def _process_source(item, request, store, initial):
    """有界批次读取；合作暂停仅提交已写完整批次，余下行恢复后重读。"""
    state, control = store.state, store.control
    index = state["source"]
    name = state["names"][index]
    total = len(state["names"])
    control.milestone("source_started", source=str(item[0]), ordinal=index + 1, total=total)
    with engine._source(item) as source:
        bom, _, _ = encoding_of(source)
    state.setdefault("source_kept_before", state["counts"]["output_lines"])
    if state["offset"] == 0:
        store.output.append(name, bom)
        audit_name = state["audit_names"].get(name)
        if audit_name is not None:
            store.output.append(audit_name, b"")
        state["offset"] = len(bom)
        state["read_bytes"] += len(bom)
    batch, occupied = [], 0
    limit = min(4 * 1024 * 1024, request.memory_mb * 1024 * 1024 // 8)

    def flush():
        _flush_batch(batch, item, request, store, name, bom)
        control.report("过滤并保存结果", state["read_bytes"], max(1, state["read_total"]),
                       f"第 {index + 1}/{total} 个文件：{item[0]}",
                       eta_current=state["read_bytes"] - initial)
        if store.due():
            store.checkpoint()

    with closing(raw_records(item, control, state["offset"])) as records:
        for row in records:
            batch.append(row)
            occupied += len(row[1]) + (len(row[0]) if row[0] is not None else 0) + 256
            if len(batch) >= _BATCH_ROWS or occupied >= limit:
                control.check()
                flush()
                batch, occupied = [], 0
        if batch:
            control.check()
            flush()
    if name in state["marked_outputs"]:
        store.output.sync()
        validate_marked_output(safe(store.stage / "result", name), control)
    lines = state["line"]
    kept = state["counts"]["output_lines"] - state.pop("source_kept_before")
    state.update(source=index + 1, offset=0, line=0)
    store.checkpoint()
    if control.callback is not None:
        control.callback(dict(source_result=dict(event="filter_written", source_index=index,
            source=str(item[0]), ordinal=index + 1, total=total, lines=lines, kept=kept)))


def _publish(items, store):
    """先保存发布身份再重命名；重启可识别已经发布的同一结果而不重复写入。"""
    state, control, stage = store.state, store.control, store.stage
    destination = stage.parent / ("wordlist-" + stage.name.removeprefix(".wordlist-resume-"))
    if state.get("result") and destination.exists():
        if list(engine._signature(engine._plain_path(destination).stat())[:2]) != state["result_identity"]:
            raise ValueError("字典过滤结果目录身份变化，不能确认结果；请检查输出目录。")
        root = destination
    else:
        if os.path.lexists(destination):
            raise FileExistsError(f"过滤结果目录已存在：{destination}；已有文件未修改。")
        root = safe(stage, "result")
    for name in [*state["names"], *state["audit_names"].values()]:
        path = safe(root, name)
        if name not in state["sizes"] or not path.is_file() or path.stat().st_size != state["sizes"][name]:
            raise ValueError(f"过滤结果缺失或长度变化：{path}；不能发布不完整结果。")
    if root == destination:
        return state["result"]
    for item in items:
        control.check()
        with engine._source(item):
            pass
    counts = state["counts"]
    result = dict(**counts, duplicate_lines=0, removed_lines=counts["input_lines"] - counts["output_lines"],
                  output_dir=str(destination), files=[str(destination / name) for name in state["names"]],
                  filtered_files_output=[str(destination / name) for name in state["audit_names"].values()],
                  elapsed_seconds=control.elapsed_seconds, input_bytes=state["read_total"],
                  line_issues=state["line_issues"], skipped_sources=state["skipped_sources"])
    state.update(phase="ready", result=result, result_identity=list(engine._signature(root.stat())[:2]))
    store.checkpoint()
    control.report("完成", max(1, state["read_total"]), max(1, state["read_total"]), "过滤结果已准备完成，原字典未修改。")
    control.check()
    root.rename(destination)
    return result


def run_filter(request, cancel, callback):
    """独立过滤入口；复用现有规则及恢复目录所有权，不调用任何去重算法。"""
    from .wordlist_resume import checkpoint_path, _checkpoint_lock, _same_request
    if not request.output_dir or not request.output_dir.strip():
        raise ValueError("输出目录不能为空；请选择保存位置。")
    if not (request.filter_length or request.filter_chinese):
        raise ValueError("字典过滤需要至少勾选一项：位数限制或去掉包含汉字的密码。")
    control = engine._Control(request, cancel, callback)
    # 输入校验只显示阶段，不能把文件数量的 100% 混入整批字节进度。
    original = control.callback
    def progress(value):
        if value.get("phase") == "校验输入":
            value = dict(value, current=0, total=1)
        if original is not None:
            original(value)
    control.callback = progress if original is not None else None
    items = engine._validate(request, control)[0]
    stage = checkpoint_path(request)
    stage.parent.mkdir(parents=True, exist_ok=True)
    marker = stage / "owner.json"
    identity = json.loads(json.dumps(asdict(request)))
    sources = [[str(path), list(signature)] for path, signature in items]
    if has_json(marker):
        owner = read_json(marker)
        if (owner.get("owner") != stage.name or owner.get("backend") != "filter-v1"
                or not _same_request(owner.get("request"), identity) or owner.get("sources") != sources):
            raise ValueError("过滤字典、规则或恢复记录已变化；请恢复原文件，或取消旧任务后重新开始。")
        inspect_filter(stage, owner)
    else:
        if stage.exists():
            raise ValueError("过滤恢复目录缺少所有权记录，未写入或清理；请重新开始。")
        stage.mkdir()
        names = [path.name for path in engine._dedup_output_paths(stage / "result", [item[0] for item in items], "过滤")]
        state = dict(phase="read", source=0, offset=0, line=0, read_bytes=0,
                     read_total=sum(item[1][2] for item in items), elapsed=0.0,
                     counts=dict(input_lines=0, output_lines=0, filtered_lines=0, skipped_lines=0),
                     names=names, sizes={}, audit_names={name: "过滤掉的密码/" + name for name in names}
                     if request.save_removed else {}, marked_outputs=[], line_issues={},
                     skipped_sources=control.skipped_sources)
        owner = dict(owner=stage.name, backend="filter-v1", request=identity, sources=sources, state=state)
        atomic_json(marker, owner)
    with _checkpoint_lock(stage), closing(FilterStore(stage, owner, control)) as store:
        state = store.state
        destination = stage.parent / ("wordlist-" + stage.name.removeprefix(".wordlist-resume-"))
        if state.get("result") and destination.exists():
            return _publish(items, store)
        store.restore()
        initial = state["read_bytes"]
        control.begin_eta("过滤并保存结果", max(0, state["read_total"] - initial))
        try:
            control.report("过滤并保存结果", initial, max(1, state["read_total"]), "按原始顺序过滤，保留重复行。",
                           eta_current=0)
            while state["source"] < len(items):
                _process_source(items[state["source"]], request, store, initial)
            return _publish(items, store)
        except (engine.WordlistCancelled, TimeoutError):
            store.checkpoint()
            raise
