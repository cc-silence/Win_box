"""可恢复的多文件对比：只读参考索引，目标保序过滤并事务化追加输出。"""

from contextlib import closing
from dataclasses import asdict
import json
import os
from pathlib import Path

from . import wordlist_operations as engine
from .wordlist_compare_sources import select_sources
from .wordlist_compare_store import CompareStore, progress_value
from .wordlist_compare_output import audit_names, output_names
from .wordlist_encoding import raw_records, encoding_of, BOMS, validate_marked_output
from .wordlist_partition_files import atomic_json, has_json, read_json, safe

_BATCH_ROWS = 4096


def _prepare(groups, request, control, store):
    """冻结三轮文件筛选结果；目标内部去重归属只由预先选定的优先级决定。"""
    state = store.state
    references, targets = select_sources(groups, control, state,
                                          save_progress=lambda: store.checkpoint() if store.due() else None)
    items = groups[0] + groups[1]
    names = engine._dedup_output_paths(store.stage / "result", [items[i][0] for i in targets])
    state["names"] = {str(index): path.name for index, path in zip(targets, names)}
    if request.save_removed:
        state["audit_names"] = audit_names(state["names"])
    if request.compare_inner_dedup:
        targets.sort(key=lambda i: -items[i][1][2] if request.dedup_prefer_large else items[i][1][2])
    state["plan"] = references + targets
    state["read_total"] = sum(items[i][1][2] for i in state["plan"])
    store.configure_entries(request, state["read_total"])
    state["phase"] = "read"
    store.checkpoint()


def _flush_batch(batch, reference, item, request, store, output, bom, name):
    """同一遍先排除参考命中，再做可选目标内部去重；输出保留原字节和行序。"""
    state, counts, control = store.state, store.state["counts"], store.control
    if reference:
        store.insert(key for key, _ in batch if key is not None)
        counts["reference_lines"] += len(batch)
        for number, (key, _raw) in enumerate(batch, state["line"] + 1):
            if key is not None:
                continue
            counts["reference_skipped_lines"] += 1
            issues = state.setdefault("reference_line_issues", {})
            detail = issues.setdefault(str(item[0]), dict(skipped_lines=0, sample_lines=[]))
            detail["skipped_lines"] += 1
            if len(detail["sample_lines"]) < 10:
                detail["sample_lines"].append(number)
    else:
        accepted = []
        for number, (key, raw) in enumerate(batch, state["line"] + 1):
            if engine._accept_record(key, request, item[0], number, control, counts):
                accepted.append((key, raw))
            elif store.audit is not None:
                store.audit.write("filtered", raw)
        found = store.matching((key for key, _ in accepted), remember=request.compare_inner_dedup)
        new_keys = set()
        for key, raw in accepted:
            if key in found or (request.compare_inner_dedup and key in new_keys):
                if store.audit is not None:
                    store.audit.write("duplicates", raw)
                continue
            if not bom and output.tell() == 0 and any(raw.startswith(marker) for marker, _, _ in BOMS):
                output.write(engine._UTF8_BOM)
                state.setdefault("marked_outputs", []).append(name)
                counts["encoding_note"] = "结果首条内容形似编码头，已添加明确 UTF-8 BOM；原字典不变。"
            output.write(raw)
            counts["output_lines"] += 1
            if request.compare_inner_dedup:
                new_keys.add(key)
        counts["input_lines"] += len(batch)
    consumed = sum(len(raw) for _, raw in batch)
    state["offset"] += consumed
    state["read_bytes"] += consumed
    state["line"] += len(batch)


def _process_source(index, groups, request, store, initial):
    """有界批次推进；暂停仅保存已完成批次，恢复精确定位到原始字节边界。"""
    state, control = store.state, store.control
    items = groups[0] + groups[1]
    item = items[index]
    reference = index < len(groups[0])
    name = state["names"].get(str(index))
    output = None
    with engine._source(item) as source:
        bom, _, _ = encoding_of(source)
    phase = "读取参考" if reference else "对比并保存结果"
    side = "参考字典" if reference else "目标字典"
    side_plan = [i for i in state["plan"] if (i < len(groups[0])) == reference]
    ordinal = side_plan.index(index) + 1
    control.milestone("source_started", source=str(item[0]), ordinal=ordinal, total=len(side_plan), scope=side)
    kept_before = state.setdefault("source_kept_before", state["counts"]["output_lines"])
    try:
        if not reference:
            path = safe(store.stage / "result", name)
            output = path.open("a+b", buffering=262144)
            if store.audit is not None:
                store.audit.begin(index, bom)
        if state["offset"] == 0:
            state["offset"] = len(bom)
            state["read_bytes"] += len(bom)
            if output is not None:
                output.write(bom)
        batch, occupied = [], 0
        limit = min(8 * 1024 * 1024, request.memory_mb * 1024 * 1024 // 8)
        with closing(raw_records(item, control, state["offset"])) as records:
            for row in records:
                batch.append(row)
                occupied += len(row[1]) + (len(row[0]) if row[0] is not None else 0) + 256
                if len(batch) >= _BATCH_ROWS or occupied >= limit:
                    control.check()
                    _flush_batch(batch, reference, item, request, store, output, bom, name)
                    batch, occupied = [], 0
                    control.report(phase, progress_value(state), 10000,
                                   f"{side} {ordinal}/{len(side_plan)}：{item[0]}\n已读取参考 {state['counts']['reference_lines']:,} 行。",
                                   eta_current=state["read_bytes"] - initial)
                    if store.due():
                        store.checkpoint(output, name)
            if batch:
                control.check()
                _flush_batch(batch, reference, item, request, store, output, bom, name)
        if name in state.get("marked_outputs", ()):
            output.flush()
            validate_marked_output(safe(store.stage / "result", name), control)
        if not reference and store.audit is not None:
            store.audit.validate(control)
        lines, kept = state["line"], state["counts"]["output_lines"] - kept_before
        state["source"] += 1
        state["offset"] = state["line"] = 0
        state.pop("source_kept_before", None)
        store.checkpoint(output, name)
    except (engine.WordlistCancelled, TimeoutError):
        # 未完成的本批仍在内存中；offset 只反映已经处理并写入索引的批次。
        store.checkpoint(output, name)
        raise
    finally:
        if output is not None:
            output.close()
    control.report(phase, progress_value(state), 10000,
                   f"{side} {ordinal}/{len(side_plan)} 已处理：{item[0]}",
                   eta_current=state["read_bytes"] - initial)
    if control.callback is not None:
        if reference:
            control.milestone("reference_completed", source=str(item[0]), ordinal=ordinal,
                              total=len(side_plan), lines=lines)
        else:
            control.callback(dict(source_result=dict(event="result_written", source_index=index,
                source=str(item[0]), ordinal=ordinal, total=len(side_plan), lines=lines, kept=kept)))


def _publish(groups, request, store):
    """全部目标完成且来源复核通过后发布；崩溃在重命名前后均可辨认同一结果。"""
    state, control = store.state, store.control
    stage = store.stage
    destination = stage.parent / ("wordlist-" + stage.name.removeprefix(".wordlist-resume-"))
    result_dir = safe(stage, "result")
    if state.get("result") and destination.exists():
        if list(engine._signature(engine._plain_path(destination).stat())[:2]) != state["result_identity"]:
            raise ValueError("已发布结果目录身份变化；请检查输出目录。")
        for name, size in state["sizes"].items():
            path = safe(destination, name)
            if not path.is_file() or path.stat().st_size != size:
                raise ValueError(f"已发布结果缺失或变化：{path}；请重新开始。")
        return state["result"]
    if os.path.lexists(destination):
        raise FileExistsError(f"结果目录已存在：{destination}；请重新开始，已有文件未修改。")
    state["phase"] = "ready"
    store.checkpoint()
    control.report("完成", 10000, 10000, "全部目标已处理，正在复核并发布结果。")
    for group in groups:
        for item in group:
            control.check()
            with engine._source(item):
                pass
    for name in output_names(state):
        path = safe(result_dir, name)
        if name not in state["sizes"] or not path.is_file() or path.stat().st_size != state["sizes"][name]:
            raise ValueError(f"对比结果临时文件缺失或长度变化：{path}；未发布不完整结果。")
    counts = state["counts"]
    counts["duplicate_lines"] = (counts["input_lines"] - counts["output_lines"]
                                  - counts["filtered_lines"] - counts["skipped_lines"])
    result = dict(**counts, output_dir=str(destination),
                  files=[str(destination / name) for name in state["names"].values()],
                  removed_lines=counts["input_lines"] - counts["output_lines"],
                  elapsed_seconds=control.elapsed_seconds,
                  input_bytes=sum(item[1][2] for group in groups for item in group),
                  duplicate_policy="skip", duplicate_sources=state["duplicate_sources"],
                  line_issues=state["line_issues"],
                  reference_line_issues=state.get("reference_line_issues", {}))
    result["compare_workers"] = store.workers
    result["duplicate_files_output"] = [str(destination / pair["duplicates"])
                                        for pair in state.get("audit_names", {}).values()]
    result["filtered_files_output"] = [str(destination / pair["filtered"])
                                       for pair in state.get("audit_names", {}).values()]
    result["compare_worker_pids"] = store.entries.pids if store.entries is not None else []
    result["compare_worker_cpu_seconds"] = store.entries.cpu_seconds if store.entries is not None else 0.0
    if control.recovery_note:
        result["recovery_note"] = control.recovery_note
    state["result"] = result
    state["result_identity"] = list(engine._signature(result_dir.stat())[:2])
    store.checkpoint()
    control.check()
    result_dir.rename(destination)
    return result


def run_compare(request, cancel, callback):
    """对比专用入口；不改变自动/合并去重的分区多进程路线。"""
    from .wordlist_resume import checkpoint_path, _checkpoint_lock, _same_request
    if not request.output_dir or not request.output_dir.strip():
        raise ValueError("output_dir 不能为空；请选择输出目录。")
    control = engine._Control(request, cancel, callback)
    # 只启用逐行容错；输入文件缺失仍由对比来源校验明确报告，不能误当空参考。
    control.allow_missing_sources = True
    original_callback = control.callback

    def progress(payload):
        if payload.get("phase") == "校验输入":
            payload = dict(payload, current=0, total=10000)
        if original_callback is not None:
            original_callback(payload)

    control.callback = progress if original_callback is not None else None
    groups = engine._validate(request, control)
    stage = checkpoint_path(request)
    stage.parent.mkdir(parents=True, exist_ok=True)
    marker = stage / "owner.json"
    identity = json.loads(json.dumps(asdict(request)))
    identity["targets"] = list(engine._compare_target_raws(request))
    identity["target"] = identity["targets"][0] if identity["targets"] else ""
    sources = [[[str(path), list(signature)] for path, signature in group] for group in groups]
    if has_json(marker):
        owner = read_json(marker)
        if (owner.get("owner") != stage.name or owner.get("backend") != "compare-v1"
                or not _same_request(owner.get("request"), identity) or owner.get("sources") != sources):
            raise ValueError("对比字典、处理规则或恢复记录已经变化；请取消旧任务后重新开始。")
    else:
        if stage.exists():
            raise ValueError("对比恢复目录缺少所有权记录，未写入或清理；请选择新的任务。")
        stage.mkdir()
        stage_identity = engine._signature(stage.stat())[:2]
        owner = dict(owner=stage.name, backend="compare-v1", request=identity, sources=sources)
        try:
            atomic_json(marker, owner)
        except OSError:
            if engine._signature(engine._plain_path(stage).stat())[:2] == stage_identity:
                stage.rmdir()
            raise
    with _checkpoint_lock(stage):
        with closing(CompareStore(stage, request, control, owner)) as store:
            state = store.state
            destination = stage.parent / ("wordlist-" + stage.name.removeprefix(".wordlist-resume-"))
            if state.get("result") and destination.exists():
                return _publish(groups, request, store)
            try:
                if state["phase"] == "checking":
                    _prepare(groups, request, control, store)
            except (engine.WordlistCancelled, TimeoutError):
                store.checkpoint()
                raise
            store.restore_outputs()
            control.milestone("compare_workers", workers=store.workers)
            initial = state["read_bytes"]
            while state["source"] < len(state["plan"]):
                index = state["plan"][state["source"]]
                phase = "读取参考" if index < len(groups[0]) else "对比并保存结果"
                if control._eta is None or control._eta[0] != phase:
                    initial = state["read_bytes"]
                    remaining = sum((groups[0] + groups[1])[i][1][2]
                                    for i in state["plan"][state["source"]:]
                                    if (i < len(groups[0])) == (index < len(groups[0])))
                    control.begin_eta(phase, max(0, remaining - state["offset"]))
                _process_source(index, groups, request, store, initial)
            return _publish(groups, request, store)
