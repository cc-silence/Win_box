"""本地导入的不确定消息对：显式确认后才生成带未校验标记的输入。"""

import time
from dataclasses import dataclass, replace

from modules.capture_services.openwrt.result_converter import extract_beacon_ssids, _eapol_22000_line
from .models import CrackTarget


@dataclass(frozen=True)
class CaptureImportWarning:
    """绑定来源文件身份的确认说明，不保存原始帧或密码。"""
    ssid: str
    stamp: tuple
    detail: str = ("有握手数据，但消息的重放计数不匹配，无法确认属于同一次握手。"
                   "可能跑不出有效密码；仍要导入时将标记为未校验组合。"
                   "本机 CPU 不支持此类输入，请使用 GPU。")

    def __str__(self):
        return self.detail


def source_stamp(source):
    """取来源身份、大小和修改时间，确认后来源变化则重新确认。"""
    info = source.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def candidate_pairs(pairs, cancel_event=None):
    """仅枚举同一 AP/STA、同版本且必要字段齐全的计数不匹配组合。"""
    deadline = time.monotonic() + 5
    count = 0
    for (ap, sta), entry in pairs.items():
        for second in entry.m2:
            for frames, pair, delta in ((entry.m1, "80", 0), (entry.m3, "82", 1)):
                for first in frames:
                    count += 1
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("不确定组合导入已取消。")
                    if count > 20000 or time.monotonic() > deadline:
                        raise ValueError("不确定组合过多或分析超时，请缩小输入后重试。")
                    if (first["keyver"] == second["keyver"]
                            and first["replay"] != second["replay"] + delta
                            and any(first["nonce"]) and any(second["nonce"])
                            and any(second["mic"])):
                        yield ap, sta, first, second, pair


def inspect_unverified_capture(source, pairs):
    """返回可供用户确认的候选说明；缺必要数据时不提供强制导入。"""
    candidate = next(candidate_pairs(pairs), None)
    if candidate is None:
        return None
    warning = CaptureImportWarning("", source_stamp(source))
    try:
        names = extract_beacon_ssids(str(source), bssid=candidate[0])
    except ValueError as exc:
        return replace(warning, detail=f"{exc}请补填真实名称。" + warning.detail)
    return replace(warning, ssid=names.get(candidate[0], ""))


def import_unverified_capture(source, work, order, ssid, warning, pairs, cancel_event=None):
    """保留实际 EAPOL 字节；80/82 标记计数未校验，不伪造准确组合。"""
    if source_stamp(source) != warning.stamp:
        raise ValueError("来源在确认后发生变化，请重新导入并确认。")
    try:
        names = extract_beacon_ssids(str(source))
    except ValueError:
        if not ssid or ssid == "__hidden__":
            raise
        names = {}
    lines = {}
    first_ap = ""
    unnamed = set()
    for ap, sta, first, second, pair in candidate_pairs(pairs, cancel_event):
        first_ap = first_ap or ap
        # 文件级补填名称只对应预检选中的 AP，不能借给其他网络。
        name = names.get(ap) or (ssid if ap == first_ap else "")
        if not name and ap != first_ap:
            unnamed.add(ap)
            continue
        if not name or name == "__hidden__" or len(name.encode("utf-8")) > 32:
            raise ValueError("不确定组合缺少有效 SSID，请填写真实名称后重新导入。")
        lines[_eapol_22000_line(name, ap, sta, first, second, pair)] = None
    if not lines:
        raise ValueError("未找到必要字段完整的不确定组合，不能生成有效输入。")
    if source_stamp(source) != warning.stamp:
        raise ValueError("来源在导入期间发生变化，请重新导入并确认。")
    out = work / f"target-{order:03d}.22000"
    out.write_text("\n".join(lines) + "\n", encoding="ascii")
    note = "用户确认导入不确定组合；" + warning.detail
    if unnamed:
        note += f"另有 {len(unnamed)} 个信号缺少 SSID，已跳过；请拆分后补填各自真实名称。"
    return CrackTarget(hash_file=str(out), source=str(source), mode="22000", ssid=ssid,
                       bssid=first_ap, note=note)
