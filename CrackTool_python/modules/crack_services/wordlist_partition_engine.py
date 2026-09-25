"""可恢复的分区文件去重；新任务使用本引擎，旧数据库任务继续沿用旧格式。"""

from contextlib import closing, contextmanager
from dataclasses import asdict
import json
from pathlib import Path
import time

from . import wordlist_operations as engine
from .wordlist_partition_files import atomic_json, has_json, read_json, safe
from .wordlist_partition_input import partition_inputs
from .wordlist_partition_output import publish_parts, active_sources
from .wordlist_partition_pool import partition_resources, run_partitions
from .wordlist_sources import unique_sources
from .wordlist_progress_stats import PartitionLineStatistics


def inspect_partition(stage, owner):
    """主线程仅读取小型恢复清单；内容恢复和文件长度校验在后台完成。"""
    try:
        return _inspect_partition(stage, owner)
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError(f"去重恢复清单字段损坏：{stage / 'partition.json'}；请重新开始任务。") from exc


def _inspect_partition(stage, owner):
    """解析有限元数据，格式错误由公开入口转换成可恢复提示。"""
    path = stage / "partition.json"
    if not has_json(path):
        return dict(request=owner["request"], current=0, total=10000, pending_recovery=True)
    state = read_json(path)
    if state.get("owner") != stage.name or state.get("phase") not in ("partition", "dedup", "write", "ready"):
        raise ValueError("分区去重恢复记录无效。")
    if state["phase"] == "partition":
        current = int(3500 * state["read_bytes"] / max(1, state["read_total"]))
    elif state["phase"] == "dedup":
        total = sum(job["size"] for job in state["jobs"])
        done = sum(job["size"] if "result" in job else min(job["size"],
                   state.get("dedup_offsets", {}).get(job["id"], 0)) for job in state["jobs"])
        current = 3500 + int(5500 * done / max(1, total))
    else:
        current = 9000 if state["phase"] == "write" else 10000
    return dict(request=owner["request"], current=current, total=10000, pending_recovery=True,
                elapsed_seconds=state.get("elapsed", 0.0),
                line_statistics=PartitionLineStatistics(state).snapshot())


def _new_state(stage, groups, request, control):
    """冻结大小优先级及重复文件代表；同大小保持用户输入顺序。"""
    items = list(enumerate(groups))
    items.sort(key=lambda entry: (-entry[1][1][2] if request.dedup_prefer_large else entry[1][1][2]))
    counts = dict(input_lines=0, output_lines=0, filtered_lines=0, skipped_lines=0)
    representatives = unique_sources(items, control, counts)
    aliases = {str(index): list(values) for index, values in control.source_aliases.items()}
    # 整份副本不再计入密码处理或生成核对文件；冻结策略使旧检查点保持原语义。
    plan = [[index, 1, False] for index, _, _ in representatives]
    duplicate_sources = [dict(path=str(groups[alias][0]), duplicate_of=str(groups[index][0]))
                         for index, values in control.source_aliases.items()
                         for alias in values if alias != index]
    read_total = sum(groups[index][1][2] for index, _, _ in plan)
    workers, per_worker = partition_resources(request, read_total)
    buckets = max(4, workers * 2)
    while buckets < 64 and buckets * per_worker < read_total * 12:
        buckets *= 2
    return dict(owner=stage.name, phase="partition", counts=counts, source=0, offset=0, line=0,
        bom="", source_lines={}, plan=plan, aliases=aliases, input_sizes={}, jobs=[],
        buckets=min(64, buckets), duplicate_policy="skip", duplicate_sources=duplicate_sources,
        read_bytes=0, read_total=read_total,
        skipped_sources=control.skipped_sources, line_issues={}, elapsed=0.0)


@contextmanager
def _save_paused_dedup(stage, state, offsets, control):
    """工作进程完成暂停保存后记录实际分区边界，重开页面能回显整批进度。"""
    try:
        yield
    except (InterruptedError, TimeoutError):
        partial = {}
        for job in state["jobs"]:
            if "result" not in job and job["id"] in offsets:
                meta = safe(stage, "leaves/" + job["id"] + "/state.json")
                if has_json(meta):
                    saved = read_json(meta)
                    if saved.get("complete"):
                        job["result"] = saved
                    else:
                        partial[job["id"]] = saved["offset"]
        state["dedup_offsets"] = partial
        state["elapsed"] = control.elapsed_seconds
        atomic_json(stage / "partition.json", state)
        raise


def _run(request, cancel, callback):
    """同一独占目录完成分区、并行去重、三类结果归并和原子发布。"""
    from .wordlist_resume import checkpoint_path, _checkpoint_lock, _same_request, discard_checkpoint
    if request.operation not in ("auto", "merge"):
        raise ValueError("当前处理方式不支持恢复，请选择合并去重或多文件自动去重。")
    if not isinstance(request.output_dir, str) or not request.output_dir.strip():
        raise ValueError("output_dir 不能为空；请选择输出目录。")
    control = engine._Control(request, cancel, callback)
    groups = engine._validate(request, control)[0]
    stage = checkpoint_path(request)
    stage.parent.mkdir(parents=True, exist_ok=True)
    identity = json.loads(json.dumps(asdict(request)))
    signatures = [[str(path), list(signature)] for path, signature in groups]
    marker = stage / "owner.json"
    if has_json(marker):
        owner = read_json(marker)
        if owner.get("owner") != stage.name or owner.get("backend") != "partition-v1" or not _same_request(owner.get("request"), identity):
            raise ValueError("去重恢复任务或处理设置已经变化。")
        if owner["sources"] != signatures:
            missing = {row["path"] for row in control.skipped_sources}
            if [row for row in owner["sources"] if row[0] not in missing] != signatures:
                raise ValueError("原始字典发生变化，不能沿用此前去重进度。")
            discard_checkpoint(request)
            control.recovery_note = "有来源文件缺失，已重新计算剩余字典的归属；原文件未修改。"
    if not stage.exists():
        stage.mkdir()
        atomic_json(marker, dict(owner=stage.name, backend="partition-v1", request=identity, sources=signatures))
    else:
        owner = read_json(marker)
        if owner.get("backend") != "partition-v1":
            raise ValueError("去重恢复格式不匹配。")
    destination = stage.parent / ("wordlist-" + stage.name.removeprefix(".wordlist-resume-"))
    with _checkpoint_lock(stage):
        state_path = stage / "partition.json"
        state = read_json(state_path) if has_json(state_path) else _new_state(stage, groups, request, control)
        if state["owner"] != stage.name:
            raise ValueError("去重检查点所有权不匹配。")
        if not state.get("duplicate_policy") and state["counts"].get("duplicate_files"):
            control.recovery_note = "此暂停任务沿用旧版冻结的重复文件规则；新建任务将直接排除整份重复字典。"
        if state.get("result") and destination.exists():
            if list(engine._signature(engine._plain_path(destination).stat())[:2]) != state["result_identity"]:
                raise ValueError("结果目录身份已经变化。")
            return state["result"]
        control.elapsed_before = state["elapsed"]
        line_statistics = PartitionLineStatistics(state)
        control.line_statistics = line_statistics.snapshot
        control.line_issues = state["line_issues"]
        for row in state["skipped_sources"]:
            control.skip_source(row["path"], row["reason"])
        atomic_json(state_path, state)
        if state["phase"] == "partition":
            partition_inputs(stage, state, groups, request, control)
        diagnostics = dict(dedup_workers=1, dedup_worker_pids=[], dedup_cpu_seconds=0.0)
        if state["phase"] == "dedup":
            pending = [job for job in state["jobs"] if "result" not in job]
            total = sum(job["size"] for job in state["jobs"])
            offsets = dict(state.get("dedup_offsets", {}))
            offsets.update({job["id"]: job["size"] for job in state["jobs"] if "result" in job})
            initial = sum(offsets.values())
            visible = 3500 + int(5500 * initial / max(1, total))
            control.begin_eta("分区去重", max(0, total - initial))
            activities = {}
            last_commit = time.monotonic()

            def progress(job, offset, update=None):
                nonlocal visible, last_commit
                update = update or dict(activity="dedup", current=offset, total=job["size"])
                line_statistics.update(job, update)
                activity = update["activity"]
                activities[job["id"]] = activity
                if activity == "dedup":
                    offsets[job["id"]] = min(job["size"], offset)
                done = sum(offsets.values())
                visible = max(visible, 3500 + int(5500 * done / max(1, total)))
                labels = dict(split="内存预算内重新拆分", restore="恢复分区内存记录",
                              checkpoint="保存分区检查点", write="写出分区结果", dedup="精确去重")
                fraction = int(100 * update["current"] / max(1, update["total"]))
                detail = (f"{diagnostics['dedup_workers']} 个工作进程；分区 {job['id']}："
                          f"{labels[activity]} {fraction}%；整批进度不包含拆分重读量。")
                if "split" in activities.values():
                    control._eta = None
                    detail = "正在重新拆分，剩余时间待重新估算。\n" + detail
                control.report("分区去重", visible, 10000,
                    detail,
                    eta_current=max(0, done - initial))
                if time.monotonic() - last_commit >= 900:
                    state["elapsed"] = control.elapsed_seconds
                    atomic_json(state_path, state)
                    last_commit = time.monotonic()

            with _save_paused_dedup(stage, state, offsets, control), \
                    closing(run_partitions(stage, pending, request, control, progress, diagnostics)) as results:
                for job, outcome in results:
                    line_statistics.finish(job, outcome)
                    activities.pop(job["id"], None)
                    if "children" in outcome:
                        position = state["jobs"].index(job)
                        state["jobs"][position:position + 1] = outcome["children"]
                        # 拆分只重新分配原记录，总工作量按持久化分区大小重新核对。
                        total = sum(row["size"] for row in state["jobs"])
                        offsets.pop(job["id"], None)
                        initial = sum(offsets.values())
                        control.begin_eta("分区去重", max(0, total - initial))
                    else:
                        job["result"] = outcome
                        progress(job, job["size"])
                    state["elapsed"] = control.elapsed_seconds
                    if "children" in outcome or time.monotonic() - last_commit >= 900:
                        atomic_json(state_path, state)
                        last_commit = time.monotonic()
            state["phase"] = "write"
            state["diagnostics"] = diagnostics
            atomic_json(state_path, state)
        else:
            diagnostics = state.get("diagnostics", diagnostics)
        for job in state["jobs"]:
            if "result" not in job:
                raise ValueError("分区尚未全部完成，不能发布结果。")
            for name, length in job["result"]["sizes"].items():
                path = safe(stage, "leaves/" + job["id"] + "/data/" + name)
                if not path.is_file() or path.stat().st_size != length:
                    raise ValueError(f"分区输出缺失或变化：{path}")
        kept, duplicates, filtered = publish_parts(stage, state, groups, request, control)
        for item in groups:
            control.check()
            with engine._source(item):
                pass
        counts = state["counts"]
        per_source = {}
        for job in state["jobs"]:
            for tag, count in job["result"]["kept"].items():
                per_source[tag] = per_source.get(tag, 0) + count
        counts["output_lines"] = sum(per_source.values())
        counts["duplicate_lines"] = counts["input_lines"] - counts["output_lines"] - counts["filtered_lines"] - counts["skipped_lines"]
        if counts["duplicate_lines"] < 0:
            raise ValueError("去重数量不守恒，已阻止发布结果。")
        result = dict(counts, output_dir=str(destination), files=[str(destination / name) for name in kept],
            duplicate_files_output=[str(destination / name) for name in duplicates],
            filtered_files_output=[str(destination / name) for name in filtered],
            removed_lines=counts["input_lines"] - counts["output_lines"],
            elapsed_seconds=control.elapsed_seconds,
            input_bytes=sum(groups[index][1][2] for index in active_sources(state, groups)), skipped_sources=control.skipped_sources,
            line_issues=control.line_issues, storage_backend="partition-v1", **diagnostics)
        if state.get("duplicate_policy") == "skip":
            result.update(duplicate_policy="skip", duplicate_sources=state["duplicate_sources"])
        if control.recovery_note:
            result["recovery_note"] = control.recovery_note
        state.update(phase="ready", result=result, elapsed=control.elapsed_seconds,
                     result_identity=list(engine._signature((stage / "result").stat())[:2]))
        atomic_json(state_path, state)
        control.report("完成", 10000, 10000, "全部去重结果及核对文件已保存。")
        control.check()
        if control.callback:
            active = active_sources(state, groups)
            for ordinal, index in enumerate(active, 1):
                control.callback(dict(source_result=dict(event="result_written", source_index=index,
                    source=str(groups[index][0]), ordinal=ordinal, total=len(active),
                    lines=state["source_lines"].get(str(index), 0),
                    kept=per_source.get(str(index), 0))))
        control.check()
        (stage / "result").rename(destination)
        return result


def run_partitioned(request, cancel, callback):
    """读取中来源消失只重建自有中间数据；输出或检查点故障必须保留并报告。"""
    from .wordlist_resume import discard_checkpoint
    missing = set()
    while True:
        try:
            return _run(request, cancel, callback)
        except engine.WordlistSourceMissing as exc:
            path = exc.filename
            if not path or path in missing:
                raise
            missing.add(path)
            discard_checkpoint(request)
