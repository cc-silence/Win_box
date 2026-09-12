"""A 只读参考过滤 B；磁盘行标记保持 B 原始字节与重复顺序，结果另存。"""

from contextlib import closing
import os

from . import wordlist_operations as engine
from .wordlist_encoding import raw_records as _raw_records, encoding_of, BOMS, validate_marked_output


def compare_wordlists(groups, folder, staged, request, control, counts):
    """只在公共输出暂存目录写入过滤结果；调用方负责来源复核、发布及清理。"""
    references, targets = groups
    target = targets[0]
    counts["reference_lines"] = 0
    budget = (request.memory_mb * 1024 * 1024 - 8 * 1024 * 1024) // 2
    cap = min(engine._MAX_RECORDS, budget // 256)

    def incoming():
        for item in references:
            with closing(engine._records(item, control)) as records:
                for key in records:
                    counts["reference_lines"] += 1
                    yield 0, key
        with closing(_raw_records(target, control)) as records:
            for key, raw in records:
                counts["input_lines"] += 1
                yield counts["input_lines"], key

    control.report("准备比对", detail=f"目标 B：{target[0]}；结果另存，来源不修改。", force=True)
    with closing(incoming()) as records:
        pending = [(path, 1) for path in engine._partition(records, folder, 0, control)]
    mark_path = folder / "matches.tmp"
    with mark_path.open("x+b", buffering=engine._CHUNK) as marks:
        marks.truncate(counts["input_lines"])
        while pending:
            path, depth = pending.pop()
            seen, used, overflow = set(), 0, False
            with closing(engine._spool_records(path, control)) as records:
                for tag, key in records:
                    control.report("精确比对", detail=f"待处理分区 {len(pending) + 1}")
                    if tag:
                        break
                    if key not in seen:
                        cost = len(key) + 256
                        if len(seen) >= cap or used + cost > budget:
                            overflow = True
                            break
                        seen.add(key)
                        used += cost
            if overflow:
                seen.clear()
                if depth >= engine._MAX_DEPTH:
                    raise ValueError(f"参考分区持续偏斜：{target[0]}；请提高 memory_mb 后重试。")
                with closing(engine._spool_records(path, control)) as records:
                    pending.extend((child, depth + 1) for child in engine._partition(records, folder, depth, control))
            else:
                with closing(engine._spool_records(path, control)) as records:
                    for tag, key in records:
                        if tag and key in seen:
                            marks.seek(tag - 1)
                            marks.write(b"\1")
            path.unlink()
        marks.seek(0)
        with staged.open("xb", buffering=engine._CHUNK) as output:
            _copy_target(target, control, counts, marks, output)
        if counts.get("encoding_note"):
            validate_marked_output(staged, control)
    mark_path.unlink()


def _copy_target(target, control, counts, marks, output):
    """从冻结 B 保序写入过滤结果并同步文件，始终只读来源。"""
    with engine._source(target) as source:
        bom, _, _ = encoding_of(source)
        output.write(bom)
    with closing(_raw_records(target, control)) as records:
        for index, (key, raw) in enumerate(records):
            control.report("保序写入", index, counts["input_lines"], str(target[0]))
            mark = marks.read(1)
            if mark not in (b"\0", b"\1"):
                raise ValueError("比对行标记不完整；请检查磁盘后重试。")
            if mark == b"\0":
                if not bom and not counts["output_lines"] and any(raw.startswith(marker) for marker, _, _ in BOMS):
                    output.write(engine._UTF8_BOM)
                    counts["encoding_note"] = "B 首条保留内容形似编码头，结果已添加明确 UTF-8 BOM 以保留内容；原目标字典不变。"
                output.write(raw)
                counts["output_lines"] += 1
    output.flush()
    os.fsync(output.fileno())
