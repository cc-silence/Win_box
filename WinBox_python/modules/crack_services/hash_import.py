"""握手包导入校验与归一化：只产出 hashcat 可直接跑的输入。"""

import re
import shutil
import struct
from dataclasses import replace
from pathlib import Path

from modules.capture_services.openwrt.result_converter import (
    analyze_handshake_cap,
    converted_output_dir,
    extract_beacon_ssids,
    normalize_hccapx_record,
    safe_result_stem,
    unique_result_path,
    write_22000,
)

from .models import CrackTarget
from .hash_records import read_hash_records, repair_22000_mic


_CAP_SUFFIXES = {".cap", ".pcap", ".pcapng"}
_HASH_SUFFIXES = {".22000", ".hc22000"}
_HCCAPX_SUFFIXES = {".hccapx"}
_ALL_SUFFIXES = _CAP_SUFFIXES | _HASH_SUFFIXES | _HCCAPX_SUFFIXES

_BSSID_RE = re.compile(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}")


def supported_suffixes():
    """返回导入对话框的文件过滤后缀元组。"""

    return tuple(sorted(_ALL_SUFFIXES))


def _ascii_work_name(index, suffix):
    """生成无中文、无空格的会话内文件名，hashcat 在 Windows 下对 Unicode 路径支持差。"""

    return f"target-{index:03d}{suffix}"


def guess_ssid(source):
    """文件名不能证明 SSID，留空让用户明确提供真实名称。"""

    return ""


def import_handshake_files(paths, work_dir, output_dir, ssid_map=None, cancel_event=None):
    """校验并归一化用户导入的握手文件。

    参数 paths 是用户选择的文件；work_dir 是本次会话中间目录（归一化 22000
    落这里，ASCII 命名）；output_dir 是用户结果根目录；ssid_map 是
    {源文件绝对路径: 信号名}，cap 类文件转 22000 离不开 SSID，缺失直接拒收。
    cap/pcap/pcapng 先走本地 EAPOL 结构分析，无可跑包组合（none/partial）
    直接拒收并记因；22000 校验复制，hccapx 转为 22000。返回 (targets, notes)，notes 是
    逐文件的用户可读说明；密码永不进返回与日志。
    """

    work = Path(str(work_dir or ""))
    work.mkdir(parents=True, exist_ok=True)
    targets = []
    notes = []
    for order, raw in enumerate(paths or (), 1):
        if cancel_event is not None and cancel_event.is_set():
            notes.append("已取消剩余文件导入。")
            break
        source = Path(str(raw or ""))
        suffix = source.suffix.lower()
        if suffix not in _ALL_SUFFIXES or not source.is_file():
            notes.append(f"{source.name}：不支持或不存在，已跳过。")
            continue
        try:
            if suffix in _CAP_SUFFIXES:
                # 查询键必须与 SsidConfirmDialog.ssid_map 同口径规范化。
                ssid = (ssid_map or {}).get(str(source), "")
                target = _import_capture(source, work, order, str(ssid))
            elif suffix in _HCCAPX_SUFFIXES:
                target = _import_hccapx(source, work, order)
            else:
                target = _import_copy(source, work, order, ".22000", "22000")
            if target is not None:
                records = read_hash_records(Path(target.hash_file))
                # 同一网络的消息对保留一组，不同网络各自保存进度与结果。
                groups = {}
                for line, ssid, ap in records:
                    groups.setdefault((line.split("*")[5].lower(), ap), []).append((line, ssid))
                for index, ((_ssid_hex, ap), group) in enumerate(groups.items(), 1):
                    out = work / f"target-{order:03d}-{index:04d}.22000"
                    out.write_text("\n".join(line for line, _ssid in group) + "\n", encoding="ascii")
                    targets.append(replace(target, hash_file=str(out), ssid=group[0][1], bssid=ap))
        except Exception as exc:
            notes.append(f"{source.name}：{exc or type(exc).__name__}")
            continue
        if target is not None:
            notes.append(f"{source.name}：{target.note}")
    return tuple(targets), tuple(notes)


def suggest_cap_ssids(paths):
    """为 cap 文件预识别信号名，返回 {规范化绝对路径: SSID或空串}。

    SSID 取自包内信标而非文件名；找不到（隐藏网络或无信标）返回空串，
    由调用方弹窗请用户填写。单个文件异常不阻断其余文件。
    """

    suggestions = {}
    for raw in paths or ():
        key = str(Path(str(raw or "")))
        ssid = ""
        try:
            if Path(str(raw or "")).is_file():
                ssid = _auto_ssid(Path(str(raw)))
        except Exception:
            ssid = ""
        suggestions[key] = ssid
    return suggestions


def _auto_ssid(source):
    """按握手 AP 在包内信标中查找信号名；找不到返回空串。"""

    try:
        analysis, _pairs = analyze_handshake_cap(str(source))
    except OSError:
        return ""
    if analysis.status in {"none", "partial", "unknown"}:
        return ""
    ap = (analysis.ap or "").upper()
    if not ap:
        return ""
    try:
        beacons = extract_beacon_ssids(str(source))
    except OSError:
        return ""
    return beacons.get(ap, "")


def _import_capture(source, work, order, ssid):
    """分析 cap 类文件并转出 22000；无组合或缺 SSID 抛 RuntimeError 记因。

    SSID 为空时先按包内信标自动识别一次；仍无（隐藏网络）才要求手动补充。
    """

    ssid = str(ssid or "")
    if not ssid or ssid == "__hidden__":
        ssid = _auto_ssid(source)
    if not ssid or ssid == "__hidden__":
        raise RuntimeError("包内信标未找到信号名（可能是隐藏网络），请手动填写真实 SSID 后重导。")
    analysis, _pairs = analyze_handshake_cap(str(source))
    if analysis.status in {"none", "partial"}:
        raise RuntimeError(f"{analysis.detail}未导入。")
    if analysis.status == "unknown":
        raise RuntimeError(f"{analysis.detail}无法判断，未导入。")
    bssid = (analysis.ap or "").upper()
    if not _BSSID_RE.fullmatch(bssid):
        match = _BSSID_RE.search(analysis.detail)
        bssid = match.group(0).upper() if match else ""
    out = work / _ascii_work_name(order, ".22000")
    try:
        write_22000(str(source), ssid, bssid, out)
    except RuntimeError as exc:
        raise RuntimeError(f"{exc}未导入。")
    return CrackTarget(
        hash_file=str(out),
        source=str(source),
        mode="22000",
        ssid=ssid,
        bssid=bssid,
        note=f"已转 22000（{analysis.status}），可跑包。",
    )


def _import_copy(source, work, order, suffix, mode):
    """直接拷贝 hashcat 原生输入；空文件拒绝；信号名按文件名回填展示用。

    BSSID 尽量从文件内容解析（22000 首行 AP 字段，hccapx 首记录），
    失败留空，不阻断导入；同名信号靠该列区分。旧版或第三方转换产物若仅
    EAPOL 内 MIC 未清零，按规范清零后导入并如实备注，其余结构问题仍拒收。
    """

    if source.stat().st_size <= 0:
        raise RuntimeError("文件为空，未导入。")
    out = work / _ascii_work_name(order, suffix)
    note = f"已导入（{mode}），可直接跑包。"
    try:
        read_hash_records(source)
    except ValueError as exc:
        if "MIC" not in str(exc):
            raise
        repaired = repair_22000_mic(source.read_text(encoding="ascii"))
        if repaired is None:
            raise
        out.write_text(repaired, encoding="ascii")
        read_hash_records(out)
        note = f"已导入（{mode}）；旧版转换产物，EAPOL 内 MIC 已按规范清零，可直接跑包。"
    else:
        shutil.copyfile(str(source), str(out))
    return CrackTarget(
        hash_file=str(out),
        source=str(source),
        mode=mode,
        ssid=source.stem[:64],
        bssid=_sniff_bssid(out, mode),
        note=note,
    )


def _convert_hccapx_record(raw, offset, number):
    """转换单条 393 字节 HCCAPX 记录，返回 (22000行, 信号名, AP字节串)。

    每种拒收都说明具体哪项不对，不用一句笼统话盖住，方便用户回传定位。
    """

    if len(raw) < offset + 393:
        raise RuntimeError(f"第 {number} 条不足 393 字节，文件可能截断。")
    try:
        record = normalize_hccapx_record(raw[offset:offset + 393])
    except ValueError as exc:
        raise RuntimeError(f"第 {number} 条：{exc}") from exc
    signature, version, pair, length, ssid, keyver, mic, ap, anonce, sta, snonce, size, eapol = struct.unpack(
        "<4sIBB32sB16s6s32s6s32sH256s", record)
    if signature != b"HCPX":
        raise RuntimeError(f"第 {number} 条签名不是 HCPX，不是标准 HCCAPX 文件。")
    if version != 4:
        raise RuntimeError(f"第 {number} 条版本为 {version}，仅支持版本 4。")
    if not 1 <= length <= 32:
        raise RuntimeError(f"第 {number} 条信号名长度 {length} 无效。")
    if not 99 <= size <= 256:
        raise RuntimeError(f"第 {number} 条 EAPOL 长度 {size} 无效。")
    # 只接受客户端 EAPOL；AP EAPOL 不能直接写成 22000 客户端字段。
    if pair & 7 not in (0, 1, 2, 5):
        raise RuntimeError(f"第 {number} 条是 M3+M4 类消息对（{pair & 7}），暂不支持转换，请导入原始 CAP。")
    if keyver not in (1, 2, 3):
        raise RuntimeError(f"第 {number} 条密钥版本 {keyver} 不受支持。")
    if not any(snonce):
        raise RuntimeError(f"第 {number} 条客户端 nonce 全零。")
    if int.from_bytes(eapol[2:4], "big") + 4 != size:
        raise RuntimeError(f"第 {number} 条 EAPOL 长度字段与记录不一致。")
    if eapol[17:49] != snonce:
        raise RuntimeError(f"第 {number} 条 EAPOL 内 nonce 与记录不一致。")
    eapol = eapol[:81] + bytes(16) + eapol[97:size]
    line = "*".join(("WPA", "02", mic.hex(), ap.hex(), sta.hex(), ssid[:length].hex(),
                     anonce.hex(), eapol.hex(), f"{pair:02x}"))
    name = ssid[:length].decode("utf-8", errors="replace")
    return line, name, ap


def _import_hccapx(source, work, order):
    """将已发布 HCCAPX 记录转为 22000，供不再支持 2500 的新版引擎使用。

    多条记录逐条处理：坏记录记因跳过，好记录照常转换；全部无效才拒收整个文件。
    """

    raw = source.read_bytes()
    complete = len(raw) - len(raw) % 393 if raw else 0
    if complete <= 0:
        raise RuntimeError("HCCAPX 没有完整记录，请从原始包重新转换。")
    lines, names, skipped = [], "", []
    repaired = 0
    first_ap = b""
    for offset in range(0, complete, 393):
        number = offset // 393 + 1
        try:
            line, name, ap = _convert_hccapx_record(raw, offset, number)
        except RuntimeError as exc:
            skipped.append(str(exc))
            continue
        lines.append(line)
        repaired += raw[offset:offset + 4] == b"HCCA"
        names = names or name
        first_ap = first_ap or ap
    if not lines:
        raise RuntimeError(f"HCCAPX 记录全部无效（{skipped[0]}），请从原始包重新转换。")
    out = work / _ascii_work_name(order, ".22000")
    out.write_text("\n".join(lines) + "\n", encoding="ascii")
    note = "HCCAPX 已转换为 22000。"
    if repaired:
        note += f"{repaired} 条旧 WinBox 记录的签名和字段顺序已修复，原文件未修改。"
    if skipped:
        note += f"{len(skipped)} 条记录无效已跳过（{skipped[0]}）。"
    if len(raw) % 393:
        note += "文件末尾不足一条记录的零头已忽略。"
    return CrackTarget(hash_file=str(out), source=str(source), mode="22000",
                       ssid=names, bssid=_flat_to_bssid(first_ap.hex()), note=note)


def _flat_to_bssid(text):
    """12 位 hex 转冒号大写 MAC；格式不对返回空串。"""

    cleaned = re.sub(r"[^0-9a-fA-F]", "", str(text or ""))
    if len(cleaned) != 12:
        return ""
    try:
        raw = bytes.fromhex(cleaned)
    except ValueError:
        return ""
    return ":".join(f"{value:02X}" for value in raw)


def _sniff_bssid(path, mode):
    """从 hashcat 输入文件首条记录提取 AP 的 MAC。"""

    try:
        if mode == "2500":
            with open(path, "rb") as handle:
                record = handle.read(393)
            if len(record) < 65 or not record.startswith(b"HCPX"):
                return ""
            return _flat_to_bssid(record[59:65].hex())
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for _ in range(5):
                line = handle.readline().strip()
                if not line:
                    continue
                fields = line.split("*")
                if len(fields) >= 6 and fields[0] == "WPA":
                    return _flat_to_bssid(fields[3])
    except OSError:
        pass
    return ""


def set_target_status(targets, index, status, note=""):
    """返回替换指定下标目标状态后的新元组，不修改传入对象。"""

    items = list(targets)
    if 0 <= index < len(items):
        data = {"status": str(status)}
        if note:
            data["note"] = str(note)
        items[index] = replace(items[index], **data)
    return tuple(items)


__all__ = [
    "guess_ssid",
    "import_handshake_files",
    "set_target_status",
    "suggest_cap_ssids",
    "supported_suffixes",
]
