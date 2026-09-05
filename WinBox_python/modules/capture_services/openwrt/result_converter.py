"""抓包结果验证和格式转换边界。"""

import re
import shutil
import struct
from pathlib import Path


# Windows 文件名保留字，不区分大小写。
_WINDOWS_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"COM{i}" for i in range(1, 10)]
    + [f"LPT{i}" for i in range(1, 10)]
)

_MAX_STEM_LENGTH = 80


def safe_result_stem(ssid, bssid):
    """把信号名转换为可安全做 Windows 文件名的词干。

    参数：ssid 是扫描到的信号名（可能为空或隐藏占位）；bssid 是其 MAC。
    返回值：已处理非法字符、保留名、首尾空格圆点和长度的词干；信号名不可用时
    回退到无冒号 BSSID。绝不返回空串。
    """

    text = str(ssid or "").strip()
    if not text or text == "__hidden__":
        text = str(bssid or "").strip().replace(":", "-")
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
    text = text.strip().rstrip(". ")
    if not text:
        text = str(bssid or "").strip().replace(":", "-") or "unknown"
    if text.upper() in _WINDOWS_RESERVED_NAMES:
        text = "_" + text
    return text[:_MAX_STEM_LENGTH] or "unknown"


def unique_result_path(output_dir, stem, suffix):
    """在输出目录中返回不重名的最终路径，重名时追加 __2、__3。

    参数：output_dir 是最终产物根目录；stem 是 safe_result_stem 的结果；
    suffix 含点（如 .cap）。不创建文件，只做存在性检查。
    """

    output_dir = Path(output_dir)
    candidate = output_dir / f"{stem}{suffix}"
    counter = 2
    while candidate.exists():
        candidate = output_dir / f"{stem}__{counter}{suffix}"
        counter += 1
    return candidate


def finalize_result_file(temp_path, output_dir, stem, suffix):
    """把会话临时产物搬运为输出根目录下的最终命名文件。

    参数：temp_path 是已下载到本地会话临时目录的产物；output_dir 是用户输出根
    目录，不存在则创建。返回值：最终 Path。副作用：移动文件；输出目录不可写时
    抛异常，临时文件保留以便排查。
    """

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    final_path = unique_result_path(output_dir, stem, suffix)
    shutil.move(str(temp_path), str(final_path))
    return final_path


# pcap 全局头魔数决定字节序；纳秒变体一并兼容。
_PCAP_MAGICS = {
    b"\xd4\xc3\xb2\xa1": "<",
    b"\xa1\xb2\xc3\xd4": ">",
    b"\x4d\x3c\xb2\xa1": "<",
    b"\xa1\xb2\x3c\x4d": ">",
}

# airodump-ng 写 radiotap（127）或裸 802.11（105）；其他链路类型无法判断。
_PCAP_DLT_RADIO = 127
_PCAP_DLT_80211 = 105

_EAPOL_LLC = b"\xaa\xaa\x03\x00\x00\x00\x88\x8e"


def scan_eapol_presence(cap_path, max_bytes=64 * 1024 * 1024):
    """扫描 CAP 本地文件中是否存在 EAPOL 帧。

    参数：cap_path 是已下载的原始包；max_bytes 是扫描上限，超限只看前部。
    返回值：True（发现 EAPOL）、False（扫完确认没有）、None（魔数/链路类型不
    支持或文件损坏，无法判断）。只做存在性初筛，不做 M1-M4 完整性匹配；是否
    构成完整握手仍由后续转换器确认。纯标准库解析，不依赖外部工具。
    """

    try:
        with open(cap_path, "rb") as handle:
            blob = handle.read(max_bytes + 1)
    except OSError:
        return None
    truncated = len(blob) > max_bytes
    blob = blob[:max_bytes]
    if len(blob) < 24:
        return None
    endian = _PCAP_MAGICS.get(blob[0:4])
    if endian is None:
        return None
    try:
        dlt = struct.unpack(endian + "H", blob[20:22])[0]
    except struct.error:
        return None
    if dlt not in (_PCAP_DLT_RADIO, _PCAP_DLT_80211):
        return None
    offset = 24
    good = 0
    while offset + 16 <= len(blob):
        try:
            _ts_sec, _ts_frac, incl_len, _orig_len = struct.unpack(
                endian + "IIII", blob[offset:offset + 16]
            )
        except struct.error:
            return None
        body_start = offset + 16
        body_end = body_start + incl_len
        if incl_len <= 0 or incl_len > 100000 or _orig_len < incl_len:
            # 记录头违反规范：对齐已不可信，给不出"没有"的结论。
            return None
        if body_end > len(blob):
            # 尾部被截断（常见于杀进程收尾）：前面已有好包则判无，否则无法判断。
            return False if good > 0 else None
        if _packet_has_eapol(blob[body_start:body_end], dlt == _PCAP_DLT_RADIO):
            return True
        good += 1
        offset = body_end
    if truncated:
        # 只看了前部，不能对剩余部分下结论。
        return None
    return False if good > 0 else None


def _packet_has_eapol(frame, has_radiotap):
    """判断单个 802.11 帧是否携带 EAPOL；长度不足一律按没有处理。"""

    offset = 0
    if has_radiotap:
        if len(frame) < 4:
            return False
        tap_len = frame[2] | (frame[3] << 8)
        if tap_len <= 0 or tap_len > len(frame):
            return False
        offset = tap_len
    if len(frame) < offset + 24:
        return False
    frame_control = frame[offset] | (frame[offset + 1] << 8)
    if (frame_control >> 2) & 0x03 != 0x02:
        return False
    offset += 24
    if (frame_control & 0x0300) == 0x0300:
        offset += 6
    if (frame_control >> 4) & 0x0F >= 8:
        offset += 2
    return frame[offset:offset + 8] == _EAPOL_LLC


class CaptureResultConverter:
    """验证 PCAPNG/CAP并生成 22000；转换失败时不得删除原始包。

    converter_path 可为空，表示当前仅保留原始包。架构阶段不假定存在不受官方支持的
    Windows hcxtools 二进制，后续可接远端转换器或经过验证的外部工具。
    """

    def __init__(self, converter_path=""):
        self.converter_path = str(converter_path or "")

    @property
    def available(self):
        """返回是否已配置转换器路径；不检查或执行文件。"""

        return bool(self.converter_path)
