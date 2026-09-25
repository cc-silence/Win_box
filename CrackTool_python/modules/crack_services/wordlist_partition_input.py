"""分区读取阶段：按来源优先级顺序分流，检查点统一提交输入和核对文件位置。"""

from contextlib import closing
import time

from . import wordlist_operations as engine
from .wordlist_encoding import encoding_of, raw_records
from .wordlist_partition_files import AppendFiles, atomic_json, restore_lengths
from .wordlist_partition_worker import bucket

CHECKPOINT_SECONDS = 15 * 60


def partition_inputs(stage, state, groups, request, control):
    """单次顺序读取；跨文件优先级进入分区后仍保序，副本不再加入判重集合。"""
    folder = stage / "input"
    restore_lengths(folder, state["input_sizes"])
    files = AppendFiles(folder, state["input_sizes"], maximum=state["buckets"] + 2)
    counts = state["counts"]
    last_save = time.monotonic()
    start_read = state["read_bytes"]
    total = state["read_total"]
    control.begin_eta("准备分区", max(0, total - start_read))

    def save():
        state["input_sizes"] = files.sync()
        state["line_issues"] = control.line_issues
        state["elapsed"] = control.elapsed_seconds
        atomic_json(stage / "partition.json", state)

    try:
        while state["source"] < len(state["plan"]):
            index, multiplicity, alias = state["plan"][state["source"]]
            item = groups[index]
            control.milestone("source_started", source=str(item[0]), ordinal=state["source"] + 1,
                              total=len(state["plan"]))
            if not state["offset"]:
                with engine._source(item) as stream:
                    bom, _, _ = encoding_of(stream)
                state["offset"] = len(bom)
                state["read_bytes"] += len(bom)
                state["bom"] = bom.hex()
            with closing(raw_records(item, control, state["offset"])) as rows:
                for key, raw in rows:
                    control.check()
                    state["offset"] += len(raw)
                    state["read_bytes"] += len(raw)
                    state["line"] += 1
                    counts["input_lines"] += multiplicity
                    if engine._accept_record(key, request, item[0], state["line"], control, counts, multiplicity):
                        if alias:
                            files.record("aliases.bin", index, key)
                        else:
                            part = bucket(key, 0, state["buckets"])
                            files.record(f"bucket-{part:04d}.bin", index, key)
                    elif request.save_removed:
                        name = f"filter-{index:06d}.raw"
                        if name not in files.sizes:
                            files.append(name, bytes.fromhex(state["bom"]))
                        files.append(name, raw)
                    if state["line"] % 8192 == 0:
                        now = time.monotonic()
                        if now - last_save >= CHECKPOINT_SECONDS:
                            save()
                            last_save = time.monotonic()
                        control.report("准备分区", int(3500 * state["read_bytes"] / max(1, total)), 10000,
                            f"整批分阶段进度；正在读取第 {state['source'] + 1}/{len(state['plan'])} 个文件：{item[0].name}；读取并不代表该文件已去重完成。",
                            eta_current=state["read_bytes"] - start_read)
            state["source_lines"][str(index)] = state["line"]
            for alias_index in state["aliases"].get(str(index), []):
                state["source_lines"][str(alias_index)] = state["line"]
            state.update(source=state["source"] + 1, offset=0, line=0)
            save()
        state["jobs"] = [dict(id=name[7:-4], path="input/" + name, size=size, depth=0)
                         for name, size in files.sizes.items() if name.startswith("bucket-")]
        state["phase"] = "dedup"
        save()
    except (InterruptedError, TimeoutError):
        save()
        raise
    finally:
        files.close()
