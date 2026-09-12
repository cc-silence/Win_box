"""严格流式读取原容器记录；帧解码继续使用现有转换器，不重建包或时间戳。"""

import struct

from modules.capture_services.openwrt.result_converter import (
    _PCAP_MAGICS, _frame_by_linktype,
    _parse_beacon, _parse_eapol_key_frame,
)

MAX_CAPTURE_BYTES = 64 * 1024 * 1024
MAX_RECORDS = 200000


def capture_records(path, check, report=None):
    """产出原容器完整记录；尾部缺字节保留完整前缀，结构损坏仍拒绝。

    report 收集完整记录数、短捕获数和尾部警告；不完整记录永不补字节。
    保留 SHB/IDB 及包块全部字节；只接受已验证的 SHB/IDB/EPB/PB/SPB。
    其他块可能带有不能正确归属的元数据，拒绝而非静默丢弃。
    """
    report = report if report is not None else {}
    report.update(records=0, snaplen_short=0, warnings=[], truncated_tail=0)
    with path.open("rb") as handle:
        total = count = 0

        def read(size, eof=False, tail=False):
            nonlocal total
            check()
            data = handle.read(size)
            total += len(data)
            if total > MAX_CAPTURE_BYTES:
                raise ValueError("原始包超过 64 MiB 上限，请先缩小输入。")
            if len(data) != size and not (eof and not data):
                detail = f"偏移 {total - len(data)}：需要 {size} 字节，实际剩余 {len(data)} 字节。"
                if tail:
                    report["truncated_tail"] = 1
                    report["warnings"].append("文件尾部截断，跳过 1 条不完整记录/块；" + detail
                                              + f"仅使用此前 {count} 条完整记录，建议重新获取完整来源。")
                    return None
                raise ValueError("原始包头或首条记录截断；" + detail + "请重新获取完整来源。")
            return data

        magic = read(4)
        if magic in _PCAP_MAGICS:
            header = magic + read(20)
            endian = _PCAP_MAGICS[magic]
            major, minor, _zone, _accuracy, snaplen, link = struct.unpack(endian + "HHiiII", header[4:])
            if (major, minor) != (2, 4) or link not in (105, 127) or not 1 <= snaplen <= 100000:
                raise ValueError("仅支持标准 2.4 PCAP 的裸 802.11/radiotap 链路。")
            while True:
                head = read(16, eof=True, tail=count > 0)
                if not head:
                    break
                _seconds, fraction, size, original = struct.unpack(endian + "IIII", head)
                resolution = 1000000000 if magic in (b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d") else 1000000
                if not 0 < size <= snaplen or size > original or fraction >= resolution:
                    raise ValueError(f"PCAP 记录头无效（偏移 {total - 16}，捕获长度 {size}，原包长度 {original}，"
                                     f"snaplen {snaplen}，时间戳小数 {fraction}）。")
                body = read(size, tail=count > 0)
                if body is None:
                    break
                raw = head + body
                frame, tap = _frame_by_linktype(raw[16:], link)
                count += 1
                if count > MAX_RECORDS:
                    raise ValueError("原始包超过 200000 条记录上限。")
                report.update(records=count, last_short=size < original)
                report["snaplen_short"] += size < original
                yield "pcap", 0, (header,), raw, frame, tap
        elif magic == b"\x0a\x0d\x0d\x0a":
            prefix, section, links = [], -1, []
            first = magic
            while first:
                rest = read(8, tail=count > 0)
                if rest is None:
                    break
                head = first + rest
                if first == magic:
                    order = head[8:12]
                    if order not in (b"\x4d\x3c\x2b\x1a", b"\x1a\x2b\x3c\x4d"):
                        raise ValueError("PCAPNG 字节序标记无效。")
                    endian = "<" if order == b"\x4d\x3c\x2b\x1a" else ">"
                kind, size = struct.unpack(endian + "II", head[:8])
                minimum = {0x0a0d0d0a: 28, 1: 20, 2: 32, 3: 16, 6: 32}.get(kind)
                if minimum is None or not minimum <= size <= 1024 * 1024 or size % 4:
                    raise ValueError("PCAPNG 含不支持的块或块长度无效；仅支持 SHB/IDB/EPB/PB/SPB。")
                rest = read(size - 12, tail=count > 0)
                if rest is None:
                    break
                raw = head + rest
                if struct.unpack(endian + "I", raw[-4:])[0] != size:
                    raise ValueError("PCAPNG 块尾长度不一致。")
                options_at = {0x0a0d0d0a: 24, 1: 16}.get(kind)
                if kind == 0x0a0d0d0a:
                    if struct.unpack(endian + "HHq", raw[12:24]) != (1, 0, -1):
                        raise ValueError("仅支持 PCAPNG 1.0 未指定节长度的容器，避免拆分后元数据失真。")
                    section += 1
                    prefix, links = [raw], []
                elif kind == 1:
                    link, _reserved, snaplen = struct.unpack(endian + "HHI", raw[8:16])
                    if link not in (105, 127) or snaplen > 100000:
                        raise ValueError("PCAPNG 含不支持的链路类型或 snaplen。")
                    links.append((link, snaplen))
                    prefix.append(raw)
                    if len(links) > 64 or sum(map(len, prefix)) > 65536:
                        raise ValueError("PCAPNG 接口数量或元数据超过上限。")
                else:
                    # 额外核验 padding/选项边界，帧及链路解码仍使用已有解析器。
                    if kind in (2, 6):
                        iface = struct.unpack(endian + ("H" if kind == 2 else "I"), raw[8:10 if kind == 2 else 12])[0]
                        caplen, original = struct.unpack(endian + "II", raw[20:28])
                        if iface >= len(links) or not 0 < caplen <= original or caplen > 100000:
                            raise ValueError("PCAPNG 包引用接口或长度无效。")
                        if links[iface][1] and caplen > links[iface][1]:
                            raise ValueError("PCAPNG 包超过接口 snaplen。")
                        end = 28 + ((caplen + 3) & ~3)
                        if end > len(raw) - 4:
                            raise ValueError("PCAPNG 包或 padding 截断。")
                        options_at = end
                    else:
                        if not links:
                            raise ValueError("PCAPNG SPB 缺少接口。")
                        original = struct.unpack(endian + "I", raw[8:12])[0]
                        caplen = min(original, links[0][1] or original)
                        if not 0 < caplen <= 100000 or size != 16 + ((caplen + 3) & ~3):
                            raise ValueError("PCAPNG SPB 长度无效。")
                    start = 12 if kind == 3 else 28
                    frame, tap = _frame_by_linktype(raw[start:start + caplen], links[0 if kind == 3 else iface][0])
                    count += 1
                    if count > MAX_RECORDS:
                        raise ValueError("原始包超过 200000 条记录上限。")
                    report.update(records=count, last_short=caplen < original)
                    report["snaplen_short"] += caplen < original
                    yield "pcapng", section, tuple(prefix), raw, frame, tap
                if options_at is not None:
                    cursor = options_at
                    while cursor < size - 4:
                        if cursor + 4 > size - 4:
                            raise ValueError("PCAPNG 选项头截断。")
                        code, length = struct.unpack(endian + "HH", raw[cursor:cursor + 4])
                        cursor += 4
                        if code == 0:
                            if length or cursor != size - 4:
                                raise ValueError("PCAPNG 选项结束标记无效。")
                            break
                        cursor += (length + 3) & ~3
                        if cursor > size - 4:
                            raise ValueError("PCAPNG 选项内容截断。")
                first = read(4, eof=True, tail=count > 0)
        else:
            raise ValueError("原始包签名无效；不支持 HCCAP。")
        if not count:
            raise ValueError("原始包没有数据记录。")


def signal_frame(frame, tap):
    """只按合法管理帧地址或 ToDS/FromDS 的 EAPOL 地址归属，不扫描字节子串。

    返回 (BSSID, SSID, 密钥详情)，隐藏名称留空；不归属其他数据/控制帧。
    """
    offset = int.from_bytes(frame[2:4], "little") if tap and len(frame) >= 4 else 0
    if tap and (len(frame) < 8 or frame[0] != 0 or not 8 <= offset <= len(frame)):
        return None
    body = frame[offset:]
    if len(body) < 24:
        return None
    fc = int.from_bytes(body[:2], "little")
    if fc & 0xc403 or int.from_bytes(body[22:24], "little") & 15:
        return None
    subtype = (fc >> 4) & 15
    if (fc & 0x000c) == 0 and subtype in (0, 2, 5, 8) and not fc & 0x0303:
        ap = body[16:22]
        address = body[10:16] if subtype in (5, 8) else body[4:10]
        if ap != address or not any(ap) or ap[0] & 1:
            return None
        if len(body) < 24 + {0: 4, 2: 10, 5: 12, 8: 12}[subtype]:
            return None
        parsed = _parse_beacon(frame, tap)
        return ":".join(f"{b:02X}" for b in ap), parsed[1] if parsed else "", None
    if (fc & 0x000c) == 8 and subtype in (0, 8):
        if subtype == 8 and (len(body) < 26 or body[24] & 0x80):
            return None
        parsed = _parse_eapol_key_frame(frame, tap)
        if parsed and parsed.get("ap") and not int(parsed["ap"][:2], 16) & 1:
            return parsed["ap"], "", parsed
    return None
