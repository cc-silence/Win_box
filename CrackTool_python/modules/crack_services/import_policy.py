"""导入网络身份及自有产物收尾，供后台和主线程共用。"""

from dataclasses import dataclass
from pathlib import Path
import re

from modules.platform_services.owned_cache import delete_inventory


def network_identity(target):
    """返回精确 SSID 字节与 AP 地址；未知或有损名称不猜测身份。"""
    mac = re.sub(r"[:.\-]", "", target.bssid).lower()
    if not re.fullmatch(r"[0-9a-f]{12}", mac):
        return None
    if target.ssid_hex:
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2}){1,32}", target.ssid_hex):
            return None
        name = bytes.fromhex(target.ssid_hex)
    else:
        if not target.ssid or target.ssid == "__hidden__" or "\ufffd" in target.ssid:
            return None
        name = target.ssid.encode("utf-8")
    return (name, mac) if 1 <= len(name) <= 32 else None


@dataclass(frozen=True)
class ImportResult:
    """保留现有两项解包接口，附带去重计数、旧身份和产物所有权。"""

    targets: tuple
    notes: tuple
    skipped: int = 0
    existing: tuple = ()
    owned: tuple = ()
    successful_sources: tuple = ()
    failed_sources: tuple = ()
    skipped_names: tuple = ()
    current_duplicate_names: tuple = ()
    history_duplicate_names: tuple = ()

    def __iter__(self):
        yield self.targets
        yield self.notes

    def cleanup(self, retained, cancel):
        """仅后台删除未领取且身份未变的本次文件，保留名单所有引用。"""
        protected = {Path(value).resolve() for t in retained
                     for value in (t.hash_file, t.source, t.result_file) if value}
        for path, info in reversed(self.owned):
            if path.resolve() in protected:
                continue
            if path.is_dir() and any(path in p.parents for p in protected):
                continue
            delete_inventory(Path(path.anchor), [(path, info)], cancel)


def duplicate_signal_label(target):
    name = target.ssid or Path(target.source).name or "未知信号"
    return f"{name} [{target.bssid}]" if target.bssid else name


def duplicate_import_report(added, current_names, history_names):
    """Use the shared scrollable message dialog for complete, separated lists."""
    parts = [f"实际新增 {added} 个信号。"]
    current = tuple(dict.fromkeys(current_names))
    history = tuple(dict.fromkeys(history_names))
    if current:
        parts.append(f"存在已经导入的重复信号（{len(current)} 个），未重复导入：\n" + "\n".join(current))
    if history:
        parts.append(f"以下信号之前已跑过（{len(history)} 个），未重复导入：\n" + "\n".join(history)
                     + "\n详情请到“跑包记录”查看。")
    parts.append("本次跳过未删除原始文件，也未修改已有信号。")
    return "\n\n".join(parts)
