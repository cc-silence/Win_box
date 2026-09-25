"""去重模式专用来源预检；只缓存本次任务摘要，内容缓冲与文件大小无关。"""

import hashlib


def unique_sources(items, control, counts):
    """哈希或逐块核对期间来源消失时，排除该来源后重新选代表文件。"""
    from .wordlist_operations import WordlistSourceMissing
    remaining = list(items)
    while True:
        try:
            return _unique_sources(remaining, control, counts)
        except WordlistSourceMissing as exc:
            if not control.allow_missing_sources:
                raise
            matching = [item for _, item in remaining if str(item[0]) == exc.filename]
            if not matching:
                raise
            control.skip_source(matching[0][0], "文件不存在或读取期间已移走。")
            remaining = [(index, item) for index, item in remaining if str(item[0]) != exc.filename]


def _unique_sources(items, control, counts):
    """按已冻结优先级返回代表来源及倍数；同大小同摘要仍逐块精确核对。"""
    from .wordlist_operations import _CHUNK, _source

    control.milestone("duplicate_check_started", total=len(items))
    sizes = {}
    for index, item in items:
        control.check()
        sizes.setdefault(item[1][2], []).append((index, item))
    counts.update(duplicate_files=0, skipped_input_bytes=0,
                  hashed_input_bytes=0, verified_input_bytes=0)
    total = sum(size * len(group) for size, group in sizes.items() if len(group) > 1)
    representatives, multiplicities = {}, {}
    candidates = sum(len(group) for group in sizes.values() if len(group) > 1)
    ordinal = 0

    def report():
        control.report("文件去重", counts["hashed_input_bytes"], total,
                       f"哈希读取字节；已跳过{counts['duplicate_files']}个完全相同文件，"
                       f"减少解析 {counts['skipped_input_bytes']} 字节；"
                       f"逐块核对读取 {counts['verified_input_bytes']} 字节。")

    for size, group in sizes.items():
        if len(group) == 1:
            continue
        digests = {}
        for index, item in group:
            ordinal += 1
            control.milestone("hash_started", source=str(item[0]), ordinal=ordinal, total=candidates)
            digest = hashlib.sha256()
            with _source(item) as stream:
                while True:
                    control.check()
                    block = stream.read(_CHUNK)
                    if not block:
                        break
                    digest.update(block)
                    counts["hashed_input_bytes"] += len(block)
                    report()
            matches = digests.setdefault(digest.digest(), [])
            for representative, previous in matches:
                equal = True
                with _source(previous) as left, _source(item) as right:
                    while True:
                        control.check()
                        a, b = left.read(_CHUNK), right.read(_CHUNK)
                        counts["verified_input_bytes"] += len(a) + len(b)
                        report()
                        if a != b:
                            equal = False
                            break
                        if not a:
                            break
                if equal:
                    representatives[index] = representative
                    multiplicities[representative] = multiplicities.get(representative, 1) + 1
                    counts["duplicate_files"] += 1
                    counts["skipped_input_bytes"] += size
                    break
            else:
                # 摘要碰撞保留各个不同内容的代表，不让后续候选误归属。
                matches.append((index, item))
            report()
    control.source_aliases = {index: [index] for index, _ in items if index not in representatives}
    for index, representative in representatives.items():
        control.source_aliases[representative].append(index)
    return [(index, item, multiplicities.get(index, 1)) for index, item in items
            if index not in representatives]
