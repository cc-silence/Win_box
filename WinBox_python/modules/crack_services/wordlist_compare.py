"""A 只读参考过滤多个 B；磁盘行标记保持各 B 原始字节与重复顺序，结果另存。"""

from contextlib import closing
import os
from pathlib import Path

from . import wordlist_operations as engine
from .wordlist_encoding import raw_records as _raw_records, encoding_of, BOMS, validate_marked_output

# 标签编码：0 为参考行；目标行高 32 位为目标序号，低 32 位为行号。
_TAG_SHIFT = 32


def _dedup_sides(references, targets, control, counts):
    """两侧各自文件级去重；参考只丢弃重复文件，目标重复保留空输出占位。"""
    from .wordlist_sources import unique_sources
    kept_refs = unique_sources(list(enumerate(references)), control, counts)
    ref_stats = {key: counts.get(key, 0) for key in
                 ("duplicate_files", "skipped_input_bytes", "hashed_input_bytes", "verified_input_bytes")}
    kept_targets = unique_sources(list(enumerate(targets)), control, counts)
    for key, value in ref_stats.items():
        counts[key] = counts.get(key, 0) + value
    return kept_refs, kept_targets


def compare_wordlists(groups, folder, staged, request, control, counts):
    """只在公共输出暂存目录写入过滤结果；调用方负责来源复核、发布及清理。"""
    references, targets = groups
    if isinstance(staged, (str, bytes, os.PathLike)):
        staged = [staged]
    kept_refs, kept_targets = _dedup_sides(references, targets, control, counts)
    references = [item for _, item, _ in kept_refs]
    # 重复的目标文件不参与对比，为其保留空输出占位。
    kept_ordinals = {index for index, _, _ in kept_targets}
    for ordinal, output in enumerate(staged):
        if ordinal not in kept_ordinals:
            with Path(output).open("xb"):
                pass
    prefer_large = bool(getattr(request, "dedup_prefer_large", True))
    ordered = sorted(kept_targets, key=lambda entry: (
        (-entry[1][1][2] if prefer_large else entry[1][1][2]) if getattr(request, "compare_inner_dedup", False) else entry[0]))
    kept_items = [(ordinal, item) for ordinal, item, _ in ordered]
    counts["reference_lines"] = 0
    budget = (request.memory_mb * 1024 * 1024 - 8 * 1024 * 1024) // 2
    cap = min(engine._MAX_RECORDS, budget // 256)
    inner = bool(getattr(request, "compare_inner_dedup", False))
    filtering = bool(getattr(request, "filter_length", False) or getattr(request, "filter_chinese", False))
    if filtering:
        counts["filtered_lines"] = 0

    line_counts = {}

    def incoming():
        for item in references:
            with closing(engine._records(item, control)) as records:
                for line_number, key in enumerate(records, 1):
                    counts["reference_lines"] += 1
                    if filtering and engine._filtered(key, request, item[0], line_number):
                        counts["filtered_lines"] += 1
                        continue
                    yield 0, key
        for ordinal, item in kept_items:
            line = 0
            with closing(_raw_records(item, control)) as records:
                for key, _raw in records:
                    line += 1
                    counts["input_lines"] += 1
                    if filtering and engine._filtered(key, request, item[0], line):
                        continue
                    yield (ordinal + 1) * (1 << _TAG_SHIFT) + line, key
            line_counts[ordinal] = line

    control.report("准备比对", detail=f"参考 {len(references)} 个，目标 {len(targets)} 个；结果另存，来源不修改。", force=True)
    with closing(incoming()) as records:
        pending = [(path, 1) for path in engine._partition(records, folder, 0, control)]
    mark_paths = {}
    for ordinal, _item in kept_items:
        mark_path = folder / f"matches-{ordinal}.tmp"
        with mark_path.open("x+b", buffering=engine._CHUNK) as marks:
            marks.truncate(line_counts.get(ordinal, 0))
        mark_paths[ordinal] = mark_path
    try:
        while pending:
            path, depth = pending.pop()
            seen, used, overflow = {}, 0, False
            with closing(engine._spool_records(path, control)) as records:
                for tag, key in records:
                    control.report("精确比对", detail=f"待处理分区 {len(pending) + 1}")
                    if tag:
                        continue
                    if key not in seen:
                        cost = len(key) + 256
                        if len(seen) >= cap or used + cost > budget:
                            overflow = True
                            break
                        seen[key] = 0
                        used += cost
            if overflow:
                if depth >= engine._MAX_DEPTH:
                    raise ValueError("参考分区持续偏斜；请提高 memory_mb 后重试。")
                with closing(engine._spool_records(path, control)) as records:
                    pending.extend((child, depth + 1) for child in engine._partition(records, folder, depth, control))
                path.unlink()
                continue
            streams = {}
            try:
                for ordinal in mark_paths:
                    streams[ordinal] = mark_paths[ordinal].open("r+b", buffering=engine._CHUNK)
                with closing(engine._spool_records(path, control)) as records:
                    for tag, key in records:
                        if not tag:
                            continue
                        ordinal, line = (tag >> _TAG_SHIFT) - 1, tag & 0xFFFFFFFF
                        if ordinal not in streams:
                            continue
                        marker = seen.get(key)
                        if marker is not None and (marker == 0 or inner):
                            streams[ordinal].seek(line - 1)
                            streams[ordinal].write(b"\1")
                        elif inner and marker is None:
                            cost = len(key) + 256
                            if len(seen) >= cap or used + cost > budget:
                                overflow = True
                                break
                            seen[key] = ordinal + 1
                            used += cost
            finally:
                for stream in streams.values():
                    stream.close()
            if overflow:
                if depth >= engine._MAX_DEPTH:
                    raise ValueError("目标分区持续偏斜；请提高 memory_mb 后重试。")
                with closing(engine._spool_records(path, control)) as records:
                    pending.extend((child, depth + 1) for child in engine._partition(records, folder, depth, control))
            path.unlink()
        for ordinal, item in kept_items:
            with mark_paths[ordinal].open("rb", buffering=engine._CHUNK) as marks:
                with Path(staged[ordinal]).open("xb", buffering=engine._CHUNK) as output:
                    _copy_target(item, control, counts, marks, output, request)
            if counts.get("encoding_note"):
                validate_marked_output(staged[ordinal], control)
    finally:
        for mark_path in mark_paths.values():
            if mark_path.exists():
                mark_path.unlink()


def _copy_target(target, control, counts, marks, output, request):
    """从冻结 B 保序写入过滤结果并同步文件，始终只读来源。"""
    with engine._source(target) as source:
        bom, _, _ = encoding_of(source)
        output.write(bom)
    written = 0
    filtering = bool(getattr(request, "filter_length", False) or getattr(request, "filter_chinese", False))
    with closing(_raw_records(target, control)) as records:
        for index, (key, raw) in enumerate(records):
            control.report("保序写入", index, counts["input_lines"], str(target[0]))
            mark = marks.read(1)
            if mark not in (b"\0", b"\1"):
                raise ValueError("比对行标记不完整；请检查磁盘后重试。")
            if filtering and engine._filtered(key, request, target[0], index + 1):
                counts["filtered_lines"] = counts.get("filtered_lines", 0) + 1
                continue
            if mark == b"\0":
                if not bom and not written and any(raw.startswith(marker) for marker, _, _ in BOMS):
                    output.write(engine._UTF8_BOM)
                    counts["encoding_note"] = "B 首条保留内容形似编码头，结果已添加明确 UTF-8 BOM 以保留内容；原目标字典不变。"
                output.write(raw)
                written += 1
                counts["output_lines"] += 1
    output.flush()
    os.fsync(output.fileno())
