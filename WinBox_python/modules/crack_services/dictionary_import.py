"""跨预设导入比较：只比较元数据，允许同路径归入不同预设。"""

import time
from pathlib import Path
from .dictionary_sources import (ARCHIVE_SUFFIXES, CompressedDictionaryUnsupported,
                                 opposite_dictionary_case_labels, resolve_dictionary_sources)


def prepare_preset_import(existing, selected, cancel, others=(), preset_name="默认"):
    """冻结当前预设的导入计划，再补充其他预设的匹配名称与路径。"""
    from .dictionary_sources import prepare_dictionary_import
    started = time.monotonic()

    class Deadline:
        def is_set(self):
            if time.monotonic() - started > 120:
                raise TimeoutError("字典导入超过两分钟，请检查存储设备。")
            return cancel.is_set()

    bounded = Deadline()
    plan = prepare_dictionary_import(existing, selected, bounded)
    sizes = {}
    for source in others:
        try:
            paths = resolve_dictionary_sources([dict(source, enabled=True)], bounded, allow_empty=True)
        except CompressedDictionaryUnsupported:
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
    return plan
