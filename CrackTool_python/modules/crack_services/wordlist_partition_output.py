"""分区结果发布：顺序归并独立片段，保留重复次数和过滤原始字节。"""

from contextlib import closing
from pathlib import Path
import time

from . import wordlist_operations as engine
from .wordlist_encoding import BOMS, validate_marked_output
from .wordlist_partition_files import AppendFiles, atomic_json, records, restore_lengths, safe

CHECKPOINT_SECONDS = 15 * 60


def active_sources(state, groups):
    """按原始列表顺序列出实际处理来源；旧检查点保留原输出契约。"""
    if state.get("duplicate_policy") == "skip":
        return sorted(row[0] for row in state["plan"])
    return list(range(len(groups)))


def output_names(groups, operation):
    """三类文件共享同名消歧编号，合并模式的核对文件仍按原来源区分。"""
    source_names = [path.name for path in engine._dedup_output_paths(Path("."), [item[0] for item in groups])]
    kept = ([path.name for path in engine._dedup_output_paths(Path("."), [Path("合并字典.txt")])]
            if operation == "merge" and len(groups) > 1 else source_names)
    duplicates = ["去掉的重复密码/重复_" + name[3:] for name in source_names]
    filtered = ["过滤掉的密码/过滤_" + name[3:] for name in source_names]
    return kept, duplicates, filtered


def publish_parts(stage, state, groups, request, control):
    """输出与分片读取位置同时提交；中断重开只撤回检查点后的追加。"""
    output = stage / "result"
    kept, duplicates, filtered = output_names(groups, request.operation)
    active = active_sources(state, groups)
    published_kept = kept if request.operation == "merge" else [kept[index] for index in active]
    published_duplicates = [duplicates[index] for index in active] if request.save_removed else []
    published_filtered = [filtered[index] for index in active] if request.save_removed else []
    output.mkdir(exist_ok=True)
    write = state.setdefault("write", dict(step=0, offset=0, sizes={}, marked=[], deferred=False))
    restore_lengths(output, write["sizes"])
    files = AppendFiles(output, write["sizes"])
    names = kept + duplicates
    steps = []
    for job in state["jobs"]:
        leaf = "leaves/" + job["id"] + "/data/"
        for tag, start, length in job["result"].get("spans", []):
            steps.append(("kept_raw", leaf + "kept.txt", tag, length, start))
        for kind, filename in (("kept", "kept.bin"), ("kept", "bom.bin"), ("duplicates", "duplicates.bin")):
            if filename in job["result"]["sizes"]:
                steps.append((kind, leaf + filename, -1, job["result"]["sizes"][filename], 0))
    if request.save_removed:
        if "aliases.bin" in state["input_sizes"]:
            steps.append(("duplicates", "input/aliases.bin", -1, state["input_sizes"]["aliases.bin"], 0))
        for tag in range(len(groups)):
            name = f"filter-{tag:06d}.raw"
            if name in state["input_sizes"]:
                steps.append(("raw", "input/" + name, tag, state["input_sizes"][name], 0))
    total_bytes = sum(row[3] for row in steps)
    initial = sum(row[3] for row in steps[:write["step"]]) + write["offset"]
    consumed = initial
    control.begin_eta("保存结果", max(0, total_bytes - initial))
    last_save = time.monotonic()

    def save():
        write["sizes"] = files.sync()
        state["elapsed"] = control.elapsed_seconds
        atomic_json(stage / "partition.json", state)

    def write_key(code, key, deferred=False):
        name = names[code]
        if not files.sizes.get(name):
            if any(key.startswith(bom) for bom, _, _ in BOMS):
                if not deferred:
                    files.record("_deferred.bin", code, key)
                    return
                files.append(name, engine._UTF8_BOM)
                if name not in write["marked"]:
                    write["marked"].append(name)
        files.append(name, key + (b"\r\n" if key.endswith(b"\r") else b"\n"))

    try:
        for name in published_kept + published_duplicates + published_filtered:
            if name not in files.sizes:
                files.append(name, b"")
        while write["step"] < len(steps):
            kind, relative, tag, size, start = steps[write["step"]]
            path = safe(stage, relative)
            if kind in ("raw", "kept_raw"):
                if not 0 <= tag < len(groups):
                    raise ValueError("结果分区来源编号越界。")
                target = filtered[tag] if kind == "raw" else kept[0 if request.operation == "merge" else tag]
                with path.open("rb", buffering=262144) as stream:
                    stream.seek(start + write["offset"])
                    while write["offset"] < size:
                        control.check()
                        block = stream.read(min(262144, size - write["offset"]))
                        if not block:
                            raise ValueError("结果分区被截断，不能发布不完整结果。")
                        files.append(target, block)
                        write["offset"] += len(block)
                        consumed += len(block)
                        if time.monotonic() - last_save >= CHECKPOINT_SECONDS:
                            save()
                            last_save = time.monotonic()
                        control.report("保存结果", 9000 + int(1000 * consumed / max(1, total_bytes)), 10000,
                            "正在归并去重结果及核对文件。", eta_current=consumed - initial)
            else:
                with closing(records(path, write["offset"])) as rows:
                    for number, (tag, key, offset) in enumerate(rows, 1):
                        control.check()
                        if tag >= len(groups):
                            raise ValueError("结果分区来源编号越界。")
                        code = (0 if request.operation == "merge" else tag) if kind == "kept" else len(kept) + tag
                        write_key(code, key)
                        consumed += offset - write["offset"]
                        write["offset"] = offset
                        if number % 8192 == 0:
                            if time.monotonic() - last_save >= CHECKPOINT_SECONDS:
                                save()
                                last_save = time.monotonic()
                            control.report("保存结果", 9000 + int(1000 * consumed / max(1, total_bytes)), 10000,
                                "正在归并去重结果及核对文件。", eta_current=consumed - initial)
            write.update(step=write["step"] + 1, offset=0)
            if time.monotonic() - last_save >= CHECKPOINT_SECONDS:
                save()
                last_save = time.monotonic()
        # 延后 BOM 外观的首行，避免无 BOM 二进制内容被误识别为文件编码头。
        if not write["deferred"]:
            files.sync()
            deferred = output / "_deferred.bin"
            if deferred.exists():
                with closing(records(deferred, write["offset"])) as rows:
                    for code, key, offset in rows:
                        control.check()
                        write_key(code, key, deferred=True)
                        write["offset"] = offset
                        if time.monotonic() - last_save >= CHECKPOINT_SECONDS:
                            save()
                            last_save = time.monotonic()
            write.update(deferred=True, offset=0)
            save()
        for name in write["marked"]:
            validate_marked_output(safe(output, name), control)
        files.close()
        # 已提交 deferred=True 后可删除中转文件；恢复时无需它。
        if "_deferred.bin" in write["sizes"]:
            del write["sizes"]["_deferred.bin"]
            atomic_json(stage / "partition.json", state)
            (output / "_deferred.bin").unlink(missing_ok=True)
        return published_kept, published_duplicates, published_filtered
    except (InterruptedError, TimeoutError):
        save()
        raise
    finally:
        files.close()
