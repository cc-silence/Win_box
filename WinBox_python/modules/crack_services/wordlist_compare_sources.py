"""对比任务三轮文件查重；字节大小筛选，摘要缓存，完整内容确认。"""

import hashlib

from . import wordlist_operations as engine


def select_sources(groups, control, state, save_progress=lambda: None):
    """参考内部、目标内部、两侧交叉依次筛选；只排除任务引用，不动来源。"""
    items = groups[0] + groups[1]
    reference_count = len(groups[0])
    counts = state["counts"]
    hashes = state.setdefault("hashes", {})
    equal_pairs = state.setdefault("equal_pairs", {})
    size_counts = {}
    for item in items:
        size_counts[item[1][2]] = size_counts.get(item[1][2], 0) + 1
    total = sum(item[1][2] for item in items if size_counts[item[1][2]] > 1)
    candidates = sum(size_counts[item[1][2]] > 1 for item in items)
    hash_done = sum(items[int(index)][1][2] for index in hashes)
    duplicates = []
    duplicate_indices = []

    def report(extra=0):
        save_progress()
        current = min(1000, (hash_done + extra) * 1000 // max(1, total))
        control.report("文件去重", current, 10000,
                       f"已确认 {len(duplicates)} 个重复文件；整批进度包含文件核对、参考读取和目标处理。")

    def digest(index):
        nonlocal hash_done
        cache_key = str(index)
        if cache_key not in hashes:
            item = items[index]
            control.milestone("hash_started", source=str(item[0]),
                              ordinal=len(hashes) + 1, total=candidates)
            value, consumed = hashlib.sha256(), 0
            with engine._source(item) as stream:
                while True:
                    control.check()
                    block = stream.read(engine._CHUNK)
                    if not block:
                        break
                    value.update(block)
                    consumed += len(block)
                    counts["hashed_input_bytes"] += len(block)
                    report(consumed)
            hashes[cache_key] = value.hexdigest()
            hash_done += consumed
        return hashes[cache_key]

    def equal(left, right):
        # 调用方先按大小分组；即使摘要碰撞，也不能丢掉不同内容。
        if digest(left) != digest(right):
            return False
        pair = f"{min(left, right)}:{max(left, right)}"
        if pair not in equal_pairs:
            with engine._source(items[left]) as a, engine._source(items[right]) as b:
                while True:
                    control.check()
                    first, second = a.read(engine._CHUNK), b.read(engine._CHUNK)
                    counts["verified_input_bytes"] += len(first) + len(second)
                    report()
                    if first != second or not first:
                        equal_pairs[pair] = first == second
                        break
        return equal_pairs[pair]

    def record(index, previous, scope):
        duplicate_indices.append(index)
        duplicates.append(dict(path=str(items[index][0]),
                               duplicate_of=str(items[previous][0]), scope=scope))

    def internal(indices, scope):
        control.milestone("duplicate_check_started", total=len(indices), scope=scope)
        buckets, kept = {}, []
        for index in indices:
            control.check()
            representatives = buckets.setdefault(items[index][1][2], [])
            for previous in representatives:
                if equal(previous, index):
                    record(index, previous, scope)
                    break
            else:
                representatives.append(index)
                kept.append(index)
        return kept

    references = internal(list(range(reference_count)), "参考字典内部")
    targets = internal(list(range(reference_count, len(items))), "目标字典内部")
    control.milestone("duplicate_check_started", total=len(references) + len(targets),
                      scope="参考与目标交叉")
    by_size = {}
    for index in references:
        by_size.setdefault(items[index][1][2], []).append(index)
    surviving = []
    for index in targets:
        control.check()
        for previous in by_size.get(items[index][1][2], ()):
            if equal(previous, index):
                record(index, previous, "参考与目标交叉")
                break
        else:
            surviving.append(index)
    state["duplicate_sources"] = duplicates
    counts["duplicate_files"] = len(duplicates)
    counts["skipped_input_bytes"] = sum(items[index][1][2] for index in duplicate_indices)
    return references, surviving
