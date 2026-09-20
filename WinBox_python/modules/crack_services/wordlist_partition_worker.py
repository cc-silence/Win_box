"""单分区精确去重及可恢复内存快照；每个任务目录只由一个进程写入。"""

from pathlib import Path
import hashlib
import os
import time
import uuid

from .wordlist_partition_files import (AppendFiles, atomic_json, clear_owned,
    has_json, read_json, records, restore_lengths, safe, write_record)
from .wordlist_encoding import BOMS

CHECKPOINT_SECONDS = 15 * 60


def report_work(control, activity, current, total, offset=0, kept=None):
    """工作边界与批次真实进度；拆分读取不冒充已经完成的去重工作量。"""
    now = time.monotonic()
    if control.callback and (control.phase != activity or now - control.last >= .75):
        control.phase, control.last = activity, now
        control.callback(dict(offset=offset, activity=activity, current=current, total=total, kept=kept))


def bucket(key, depth, count):
    """固定内容摘要只负责分区，所有进程和重启保持相同映射。"""
    if depth == 0:
        import zlib
        return zlib.crc32(key) % count
    return int.from_bytes(hashlib.blake2b(key, digest_size=8,
        person=depth.to_bytes(8, "little")).digest(), "little") % count


def process_partition(stage, job, memory_bytes, audit, control):
    """预算内完整字节判等；溢出返回子分区，暂停保存有界内存键及重复输出位置。"""
    source = safe(stage, job["path"])
    folder = safe(stage, "leaves/" + job["id"])
    folder.mkdir(parents=True, exist_ok=True)
    meta = folder / "state.json"
    state = read_json(meta) if has_json(meta) else dict(offset=0, sizes={}, kept={}, duplicates={}, seen="")
    if state.get("complete"):
        for name, size in state["sizes"].items():
            if safe(folder / "data", name).stat().st_size != size:
                raise ValueError("已完成分区的输出文件发生变化。")
        return state
    restore_lengths(folder / "data", state["sizes"])
    seen = {}
    used = 0
    if state["seen"]:
        keys_path = safe(folder, state["seen"])
        keys_size = keys_path.stat().st_size
        report_work(control, "restore", 0, keys_size)
        for number, (tag, key, position) in enumerate(records(keys_path), 1):
            control.check()
            seen[key] = tag
            used += len(key) + 320
            if number % 8192 == 0:
                report_work(control, "restore", position, keys_size)
    if used > memory_bytes:
        seen.clear()
        return split_partition(stage, job, control)
    outputs = AppendFiles(folder / "data", state["sizes"])
    last_checkpoint = last_report = time.monotonic()
    since_check = 0

    def checkpoint():
        report_work(control, "checkpoint", 0, len(seen), kept=len(seen))
        previous = state["seen"]
        name = uuid.uuid4().hex + ".keys"
        pending = folder / name
        try:
            with pending.open("xb", buffering=262144) as stream:
                for number, (key, tag) in enumerate(seen.items(), 1):
                    write_record(stream, tag, key)
                    if number % 8192 == 0:
                        report_work(control, "checkpoint", number, len(seen))
                stream.flush()
                os.fsync(stream.fileno())
            state["sizes"] = outputs.sync()
            state["seen"] = name
            atomic_json(meta, state)
        except BaseException:
            state["seen"] = previous
            pending.unlink(missing_ok=True)
            raise
        for path in folder.glob("*.keys"):
            if path.name != name:
                safe(folder, path.name).unlink()

    try:
        report_work(control, "dedup", state["offset"], job["size"], state["offset"], kept=len(seen))
        for tag, key, offset in records(source, state["offset"]):
            # 检查发生在记录消费前，检查点位置始终对应已处理的数据。
            control.check()
            if key in seen:
                state["duplicates"][str(tag)] = state["duplicates"].get(str(tag), 0) + 1
                if audit:
                    outputs.record("duplicates.bin", tag, key)
            else:
                cost = len(key) + 320
                if used + cost > memory_bytes and seen:
                    outputs.close()
                    seen.clear()
                    return split_partition(stage, job, control)
                seen[key] = tag
                used += cost
                state["kept"][str(tag)] = state["kept"].get(str(tag), 0) + 1
            state["offset"] = offset
            since_check += 1
            if since_check >= 8192:
                since_check = 0
                now = time.monotonic()
                if now - last_checkpoint >= CHECKPOINT_SECONDS:
                    checkpoint()
                    last_checkpoint = time.monotonic()
                if now - last_report >= .75:
                    report_work(control, "dedup", offset, job["size"], offset, kept=len(seen))
                    last_report = now
        state["spans"] = []
        report_work(control, "write", 0, len(seen), kept=len(seen))
        for number, (key, tag) in enumerate(seen.items(), 1):
            control.check()
            if number % 8192 == 0:
                report_work(control, "write", number, len(seen))
            if any(key.startswith(bom) for bom, _, _ in BOMS):
                outputs.record("bom.bin", tag, key)
                continue
            raw = key + (b"\r\n" if key.endswith(b"\r") else b"\n")
            start = outputs.sizes.get("kept.txt", 0)
            outputs.append("kept.txt", raw)
            if state["spans"] and state["spans"][-1][0] == tag:
                state["spans"][-1][2] += len(raw)
            else:
                state["spans"].append([tag, start, len(raw)])
        state["sizes"] = outputs.sync()
        state["complete"] = True
        atomic_json(meta, state)
        return state
    except (InterruptedError, TimeoutError):
        # 最终写出被中断时撤回未提交的 kept.bin，继续时只重写本分区的结果。
        outputs.close()
        old_sizes = dict(state["sizes"])
        for name in ("kept.bin", "kept.txt", "bom.bin"):
            old_sizes.pop(name, None)
        state.pop("spans", None)
        # duplicates.bin 已消费的位置可继续；kept.bin 从内存键统一重建。
        if audit and (folder / "data/duplicates.bin").exists():
            old_sizes["duplicates.bin"] = (folder / "data/duplicates.bin").stat().st_size
        restore_lengths(folder / "data", old_sizes)
        outputs = AppendFiles(folder / "data", old_sizes)
        checkpoint()
        raise
    finally:
        outputs.close()


def split_partition(stage, job, control):
    """完整重分区后才交给协调器提交；未提交的拆分可安全重做。"""
    depth = job["depth"] + 1
    if depth > 32:
        raise ValueError("去重分区持续偏斜，无法在内存预算内完成。")
    source = safe(stage, job["path"])
    folder = safe(stage, "splits/" + job["id"])
    meta = folder / "split.json"
    if not has_json(meta):
        clear_owned(folder)
    folder.mkdir(parents=True, exist_ok=True)
    state = read_json(meta) if has_json(meta) else dict(offset=0, sizes={})
    data = folder / "data"
    restore_lengths(data, state["sizes"])
    # 拆分固定为 32 路；缓冲槽覆盖全部路数，避免逐条淘汰句柄和重复校验路径。
    files = AppendFiles(data, state["sizes"], maximum=32)
    last_save = time.monotonic()

    def save():
        report_work(control, "checkpoint", state["offset"], job["size"])
        state["sizes"] = files.sync()
        atomic_json(meta, state)

    try:
        report_work(control, "split", state["offset"], job["size"])
        for number, (tag, key, offset) in enumerate(records(source, state["offset"]), 1):
            control.check()
            index = bucket(key, depth, 32)
            files.record(f"{index:02d}.bin", tag, key)
            state["offset"] = offset
            if number % 8192 == 0:
                if time.monotonic() - last_save >= CHECKPOINT_SECONDS:
                    save()
                    last_save = time.monotonic()
                report_work(control, "split", offset, job["size"])
        save()
        children = [dict(id=job["id"] + "-" + name[:-4], path=(data / name).relative_to(stage).as_posix(),
                         size=size, depth=depth) for name, size in state["sizes"].items()]
        return dict(children=children)
    except (InterruptedError, TimeoutError):
        save()
        raise
    finally:
        files.close()
