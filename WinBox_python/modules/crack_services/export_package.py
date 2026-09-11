"""跑包目标导出：格式可用性判断与文件落盘，不碰界面。

可导三种格式：22000（归一化工作副本，直接复制）、HCCAPX（原始包是
hccapx 保留标准记录并修复旧 WinBox 布局，否则有原始抓包时重新转换）、原始文件（导入时
的原样复制）。HCCAPX 只有 M1+M2 能无损转换，PMKID 之类转不出是格式本身
的限制，不是程序问题，调用方如实告诉用户即可。
"""

import shutil
from pathlib import Path

from modules.capture_services.openwrt.result_converter import (
    normalize_hccapx_record,
    safe_result_stem,
    unique_result_path,
    write_hccapx,
)

_CAP_SUFFIXES = {".cap", ".pcap", ".pcapng"}

_FORMAT_LABELS = {
    "22000": "Hashcat 22000（通用，推荐）",
    "hccapx": "Hashcat HCCAPX（旧版兼容）",
    "source": "原始文件（导入时的原样）",
}


def available_formats(target):
    """返回 [(格式, 说明, 可用, 原因)]；不可用一定带具体原因。"""

    hash_path = Path(str(target.hash_file or ""))
    source_path = Path(str(target.source or ""))
    hash_ok = bool(target.hash_file) and hash_path.is_file()
    source_ok = bool(target.source) and source_path.is_file()
    source_suffix = source_path.suffix.lower() if source_ok else ""
    items = []
    if hash_ok:
        items.append(("22000", _FORMAT_LABELS["22000"], True, ""))
    else:
        items.append(("22000", _FORMAT_LABELS["22000"], False, "归一化文件缺失，请重新导入。"))
    if source_ok and source_suffix == ".hccapx":
        items.append(("hccapx", _FORMAT_LABELS["hccapx"], True, "直接复制原始文件。"))
    elif (source_ok and source_suffix in _CAP_SUFFIXES
            and str(target.ssid or "").strip() and str(target.bssid or "").strip()):
        items.append(("hccapx", _FORMAT_LABELS["hccapx"], True, "从原始抓包重新转换。"))
    elif not source_ok:
        items.append(("hccapx", _FORMAT_LABELS["hccapx"], False, "原始文件缺失，无法转换。"))
    else:
        items.append(("hccapx", _FORMAT_LABELS["hccapx"], False,
                      "只有含 M1+M2 的原始抓包能转 HCCAPX，PMKID 之类转不出是格式限制。"))
    if source_ok:
        items.append(("source", _FORMAT_LABELS["source"], True, ""))
    else:
        items.append(("source", _FORMAT_LABELS["source"], False, "原始文件缺失或已被移动。"))
    return tuple(items)


def export_targets(targets, fmt, out_dir):
    """导出目标到目录，返回 (导出的绝对路径列表, 逐条说明)。

    参数 fmt 取 available_formats 给出的可用格式；目录不存在自动创建。
    单个目标失败只记因跳过，不中断其余；重名自动追加 __2、__3。
    """

    root = Path(str(out_dir or ""))
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return (), (f"无法创建导出目录：{exc}",)
    exported, notes = [], []
    for target in targets or ():
        name = str(target.ssid or "") or Path(str(target.source or "")).name or "目标"
        try:
            exported.append(str(_export_one(target, fmt, root)))
        except (OSError, RuntimeError, ValueError) as exc:
            notes.append(f"{name}：{exc}")
            continue
        notes.append(f"{name}：已导出。")
    return tuple(exported), tuple(notes)


def _export_one(target, fmt, root):
    """导出单个目标并返回最终路径；条件不满足抛具体原因。"""

    stem = safe_result_stem(str(target.ssid or ""),
                            str(target.bssid or "") or Path(str(target.source or "")).stem)
    if fmt == "22000":
        source = Path(str(target.hash_file or ""))
        if not source.is_file():
            raise RuntimeError("归一化文件缺失，请重新导入。")
        return _copy_to(source, root, stem, source.suffix or ".22000")
    if fmt == "hccapx":
        return _export_hccapx(target, root, stem)
    if fmt == "source":
        source = Path(str(target.source or ""))
        if not source.is_file():
            raise RuntimeError("原始文件缺失或已被移动。")
        return _copy_to(source, root, stem, source.suffix)
    raise ValueError(f"不支持的导出格式：{fmt}")


def _export_hccapx(target, root, stem):
    """HCCAPX 导出：旧 WinBox 布局规范化，标准文件复制，抓包文件重新转换。"""

    source = Path(str(target.source or ""))
    if not source.is_file():
        raise RuntimeError("原始文件缺失，无法转换。")
    if source.suffix.lower() == ".hccapx":
        raw = source.read_bytes()
        if any(raw[offset:offset + 4] == b"HCCA" for offset in range(0, len(raw), 393)):
            if len(raw) % 393:
                raise ValueError("旧 WinBox HCCAPX 文件不完整，请从原始包重新转换。")
            normalized = b"".join(normalize_hccapx_record(raw[offset:offset + 393])
                                  for offset in range(0, len(raw), 393))
            out = unique_result_path(root, stem, ".hccapx")
            Path(out).write_bytes(normalized)
            return out
        return _copy_to(source, root, stem, ".hccapx")
    if source.suffix.lower() not in _CAP_SUFFIXES:
        raise RuntimeError("该来源类型无法转换 HCCAPX。")
    if not str(target.ssid or "").strip() or not str(target.bssid or "").strip():
        raise RuntimeError("缺少信号名或路由器 MAC，无法转换；PMKID 之类转不出是格式限制。")
    out = unique_result_path(root, stem, ".hccapx")
    write_hccapx(str(source), str(target.ssid), str(target.bssid), str(out))
    return out


def _copy_to(source, root, stem, suffix):
    """复制文件到目录并返回最终路径；重名自动追加 __2、__3。"""

    out = unique_result_path(root, stem, suffix or ".22000")
    shutil.copyfile(str(source), str(out))
    return out


__all__ = ["available_formats", "export_targets"]
