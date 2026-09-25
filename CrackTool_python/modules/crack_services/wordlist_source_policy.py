"""来源级失败策略：不预读内容，处理失败时整份撤销并汇总。"""


def skip_group(index, items, control, counts, error):
    """坏编码排除所有相同副本；仅文件缺失时让可用副本接着参与处理。"""
    from .wordlist_operations import WordlistEncodingError
    indices = control.source_aliases.get(index, [index])
    retries = []
    if not isinstance(error, WordlistEncodingError) and len(indices) > 1:
        retries = [(source, items[source], 1) for source in indices if source != index]
        counts["duplicate_files"] -= len(retries)
        counts["skipped_input_bytes"] -= sum(item[1][2] for _, item, _ in retries)
        for source in indices:
            control.source_aliases[source] = [source]
        indices = [index]
    reason = (str(error) if isinstance(error, WordlistEncodingError)
              else "文件不存在或读取期间已移走。")
    for source in indices:
        control.skip_source(items[source][0], reason)
    return set(indices), retries


def skipped_paths(control):
    """返回本轮及恢复记录中的失效来源，供结果发布排除。"""
    return {row["path"] for row in control.skipped_sources}
