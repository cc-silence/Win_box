"""跨预设导入比较：大小初筛后小文件按内容哈希确认，允许同路径归入不同预设。"""

import os
import time
from pathlib import Path
from .dictionary_sources import (ARCHIVE_SUFFIXES, HASH_LIMIT, CompressedDictionaryUnsupported,
                                 file_content_hash, opposite_dictionary_case_labels,
                                 resolve_dictionary_sources)


def prepare_preset_import(existing, selected, cancel, others=(), preset_name="默认", progress=None):
    """冻结当前预设的导入计划，再补充其他预设的匹配名称与路径。"""
    from .dictionary_sources import prepare_dictionary_import
    started = time.monotonic()

    class Deadline:
        def is_set(self):
            if time.monotonic() - started > 120:
                raise TimeoutError("字典导入超过两分钟，请检查存储设备。")
            return cancel.is_set()

    bounded = Deadline()
    plan = prepare_dictionary_import(existing, selected, bounded, verify_content=False)
    sizes = {}
    for source in others:
        try:
            paths = resolve_dictionary_sources([dict(source, enabled=True)], bounded, allow_empty=True)
        except CompressedDictionaryUnsupported:
            continue
        except OSError:
            continue
        for path in paths:
            key = (Path(path).suffix.lower() in ARCHIVE_SUFFIXES, Path(path).stat().st_size)
            sizes.setdefault(key, []).append({"preset": source["preset_name"], "path": path})
    for candidate in plan["candidates"]:
        if bounded.is_set():
            raise InterruptedError("字典导入已取消。")
        key = (Path(candidate["path"]).suffix.lower() in ARCHIVE_SUFFIXES, candidate["size"])
        details = [{"preset": preset_name, "path": path} for path in candidate["matches"]]
        details.extend(item for item in sizes.get(key, ())
                       if not opposite_dictionary_case_labels(candidate["path"], item["path"]))
        candidate["match_details"] = details
        candidate["matches"] = tuple(dict.fromkeys(item["path"] for item in details))
    plan["suspects"] = [candidate for candidate in plan["candidates"] if candidate["matches"]]
    confirmed = list(plan.get("confirmed", ()))
    hashes = {}
    total = len(plan["suspects"])
    for number, candidate in enumerate(list(plan["suspects"]), 1):
        if bounded.is_set():
            raise InterruptedError("字典导入已取消。")
        if progress is not None:
            try:
                progress(number, total, candidate["path"])
            except Exception:
                pass
        if candidate["size"] > HASH_LIMIT:
            candidate["hash_skipped"] = "large"
            continue
        try:
            targets = [candidate["path"], *[p for p in candidate["matches"]
                                            if Path(p).stat().st_size <= HASH_LIMIT]]
        except OSError:
            candidate["hash_skipped"] = "unreadable"
            continue
        if len(targets) < 2:
            candidate["hash_skipped"] = "large"
            continue
        try:
            for item in targets:
                if item not in hashes:
                    hashes[item] = file_content_hash(Path(item), bounded)
        except (OSError, InterruptedError):
            if bounded.is_set():
                raise
            for item in targets:
                hashes.pop(item, None)
            candidate["hash_skipped"] = "unreadable"
            continue
        same = [p for p in candidate["matches"] if hashes.get(p) == hashes[candidate["path"]]]
        same = [p for p in same if os.path.normcase(p) != os.path.normcase(candidate["path"])]
        if same:
            candidate["confirmed"] = True
            candidate["duplicate_of"] = same[0]
            confirmed.append({"path": candidate["path"], "duplicate_of": same[0],
                              "size": candidate["size"], "source": candidate["source"]})
            plan["suspects"].remove(candidate)
        elif all(os.path.normcase(p) == os.path.normcase(candidate["path"]) for p in candidate["matches"]):
            # 同一文件归入不同预设属于有意共享，留给用户手动确认。
            continue
        else:
            candidate["matches"] = ()
            candidate["match_details"] = []
            plan["suspects"].remove(candidate)
    plan["confirmed"] = confirmed
    return plan
