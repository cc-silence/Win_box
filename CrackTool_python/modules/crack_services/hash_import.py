"""握手包导入校验与归一化：只产出 hashcat 可直接跑的输入。"""

import re
import shutil
import struct
import time
import tempfile
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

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
from .hash_records import read_hash_records, repair_22000_mic, _parse_22000_line
from .import_policy import ImportResult, network_identity
from modules.platform_services.owned_cache import checked_path


_CAP_SUFFIXES = {".cap", ".pcap", ".pcapng"}
_HASH_SUFFIXES = {".22000", ".hc22000"}
_HCCAPX_SUFFIXES = {".hccapx"}
_WKP_SUFFIXES = {".wkp"}
_ALL_SUFFIXES = _CAP_SUFFIXES | _HASH_SUFFIXES | _HCCAPX_SUFFIXES | _WKP_SUFFIXES

_WKP_RECORD_SIZE = 2622
_WKP_MAGIC = b"CPWE"
_WKP_ESSID = 0x520
_WKP_ESSID_LENGTH = 0x540
_WKP_KEY_VERSION = 0x544
_WKP_EAPOL_LENGTH = 0x548
_WKP_AP = 0x514
_WKP_STA = 0x51A
_WKP_ANONCE = 0x54C
_WKP_SNONCE = 0x56C
_WKP_EAPOL = 0x58C
_WKP_MIC = 0x68C

_BSSID_RE = re.compile(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}")


class CaptureImportError(RuntimeError):
    """包无受支持组合或无法解析，补填 SSID 不能解决此类导入失败。"""


def supported_suffixes():
    """返回导入对话框的文件过滤后缀元组。"""

    return tuple(sorted(_ALL_SUFFIXES))


def is_capture_file(path):
    """仅按名称分类，数字轮转后缀必须完整匹配；不读取文件。"""
    suffix = Path(str(path or "")).suffix.lower()
    return suffix in _CAP_SUFFIXES or bool(re.fullmatch(r"\.pcapng-[0-9]+", suffix))


def is_supported_file(path):
    """返回导入入口是否支持该名称，存在性和内容由后台校验。"""
    return is_capture_file(path) or Path(str(path or "")).suffix.lower() in _ALL_SUFFIXES


def supported_file_patterns():
    """返回选择器通配符；宽泛轮转匹配仍须经过 is_supported_file。"""
    return tuple("*" + suffix for suffix in supported_suffixes()) + ("*.pcapng-*",)


def _ascii_work_name(index, suffix):
    """生成无中文、无空格的会话内文件名，hashcat 在 Windows 下对 Unicode 路径支持差。"""

    return f"target-{index:03d}{suffix}"


def guess_ssid(source):
    """文件名不能证明 SSID，留空让用户明确提供真实名称。"""

    return ""


def import_handshake_files(paths, work_dir, output_dir, ssid_map=None, existing_targets=(), cancel_event=None,
                           unverified_captures=None, history_identities=()):
    """校验并归一化用户导入的握手文件。

    参数 paths 是用户选择的文件；work_dir 是本次会话中间目录（归一化 22000
    落这里，ASCII 命名）；output_dir 是用户结果根目录；ssid_map 是
    {源文件绝对路径: 信号名}，cap 类文件转 22000 离不开 SSID，缺失直接拒收。
    cap/pcap/pcapng 先走本地 EAPOL 结构分析，无可跑包组合（none/partial）
    直接拒收并记因；22000 校验复制，hccapx/wkp 转为 22000。返回 (targets, notes)，notes 是
    逐文件的用户可读说明；密码永不进返回与日志。
    """

    work = Path(str(work_dir or "")).absolute()
    if work.exists():
        checked_path(Path(work.anchor), work)
        work = work / f"import-{uuid4().hex}"
    work.mkdir(parents=True, exist_ok=False)
    owned = [(work, checked_path(Path(work.anchor), work))]
    targets = []
    notes = []
    existing = []
    deadline = time.monotonic() + 300
    for target in existing_targets:
        if (cancel_event is not None and cancel_event.is_set()) or time.monotonic() > deadline:
            return ImportResult((), ("导入已取消或达到时间上限，未添加信号。",), owned=tuple(owned))
        identity = network_identity(target)
        if not target.ssid_hex:
            try:
                records = read_hash_records(Path(target.hash_file))
                identities = {network_identity(replace(target, ssid_hex=line.split("*")[5], bssid=ap))
                              for line, _ssid, ap in records}
                if len(identities) == 1:
                    identity = identities.pop()
            except (OSError, ValueError, UnicodeError):
                pass  # 旧工作副本缺失时只使用无损模型元数据，不改旧目标。
        existing.append((target, identity))
    history_seen = frozenset(history_identities)
    seen = {identity for _target, identity in existing if identity is not None} | history_seen
    skipped = 0
    skipped_names = []
    current_duplicate_names, history_duplicate_names = [], []
    successful, failed = [], []
    for order, raw in enumerate(paths or (), 1):
        if cancel_event is not None and cancel_event.is_set():
            notes.append("已取消剩余文件导入。")
            break
        if time.monotonic() > deadline or order > 20000:
            notes.append("导入达到时间或条目上限，请缩小范围后继续。")
            break
        source = Path(str(raw or ""))
        suffix = source.suffix.lower()
        try:
            if not is_supported_file(source) or not source.is_file():
                raise ValueError("不支持或不是普通文件，已跳过。")
            if source.stat().st_size > 64 * 1024 * 1024:
                raise ValueError("单个输入超过 64 MiB，请先拆分文件后导入。")
            with tempfile.TemporaryDirectory(prefix=".prepare-", dir=work) as temporary:
                stage = Path(temporary)
                if is_capture_file(source):
                    # 查询键必须与 SsidConfirmDialog.ssid_map 同口径规范化。
                    ssid = (ssid_map or {}).get(str(source), "")
                    target = _import_capture(source, stage, order, str(ssid or ""),
                                             (unverified_captures or {}).get(str(source)), cancel_event)
                elif suffix in _HCCAPX_SUFFIXES:
                    target = _import_hccapx(source, stage, order)
                elif suffix in _WKP_SUFFIXES:
                    target = _import_wkp(source, stage, order, cancel_event)
                else:
                    target = _import_copy(source, stage, order, ".22000", "22000")
                records = read_hash_records(Path(target.hash_file)) if target is not None else ()
            if target is not None:
                # 同一网络的消息对保留一组，不同网络各自保存进度与结果。
                groups = {}
                for line, ssid, ap in records:
                    groups.setdefault((line.split("*")[5].lower(), ap), []).append((line, ssid))
                duplicate_count = 0
                for index, ((ssid_hex, ap), group) in enumerate(groups.items(), 1):
                    candidate = replace(target, target_id=uuid4().hex, ssid=group[0][1], bssid=ap, ssid_hex=ssid_hex)
                    identity = network_identity(candidate)
                    if identity is not None and identity in seen:
                        skipped += 1
                        from .import_policy import duplicate_signal_label
                        (history_duplicate_names if identity in history_seen else current_duplicate_names).append(
                            duplicate_signal_label(candidate))
                        if identity in history_seen:
                            notes.append(f"{candidate.ssid or candidate.bssid}：跑包记录中已跑过，按重复信号跳过。")
                        duplicate_count += 1
                        skipped_names.append(candidate.ssid or Path(source).name or candidate.bssid or "未知信号")
                        continue
                    out = work / f"target-{order:03d}-{index:04d}.22000"
                    handle = out.open("x", encoding="ascii")
                    try:
                        with handle:
                            handle.write("\n".join(line for line, _ssid in group) + "\n")
                    finally:
                        owned.append((out, out.stat()))
                    targets.append(replace(candidate, hash_file=str(out)))
                    if identity is not None:
                        seen.add(identity)
                detail = target.note if duplicate_count < len(groups) or "无效" in target.note or "忽略" in target.note else ""
                notes.append(f"{source}：{detail} 校验完成，{len(groups) - duplicate_count} 个信号待提交，跳过 {duplicate_count} 个重复信号。")
                successful.append(str(source))
        except Exception as exc:
            notes.append(f"{source}：{exc or type(exc).__name__}")
            failed.append(str(source))
            continue
    return ImportResult(tuple(targets), tuple(notes), skipped, tuple(existing), tuple(owned), tuple(successful), tuple(failed),
                        tuple(skipped_names), tuple(current_duplicate_names), tuple(history_duplicate_names))


def suggest_cap_ssids(paths):
    """为 cap 文件预识别信号名，返回 {规范化绝对路径: SSID或空串}。

    SSID 取自包内信标而非文件名；找不到（隐藏网络或无信标）返回空串，
    由调用方弹窗请用户填写。单个文件异常不阻断其余文件。
    """

    return prepare_cap_ssids(paths)[0]


def prepare_cap_ssids(paths, cancel_event=None):
    """后台预识别；建议为 None 表示包不可导入，空串表示需要确认名称。"""
    suggestions, diagnostics = {}, {}
    for raw in paths or ():
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("已取消名称预识别。")
        key = str(Path(str(raw or "")))
        ssid = ""
        try:
            ssid = _auto_ssid(Path(key))
            diagnostics[key] = "已从内容识别。" if ssid else "目标管理帧中未找到可用 SSID，请填写真实名称。"
        except CaptureImportError as exc:
            ssid = None
            diagnostics[key] = str(exc)
            from .capture_import_warning import inspect_unverified_capture
            analysis, pairs = analyze_handshake_cap(key)
            if analysis.status == "partial":
                try:
                    warning = inspect_unverified_capture(Path(key), pairs)
                except (OSError, ValueError) as warning_error:
                    diagnostics[key] = str(warning_error)
                else:
                    if warning is not None:
                        ssid = warning.ssid
                        diagnostics[key] = warning
        except ValueError as exc:
            # 组合已通过，管理帧名称缺失或冲突可由用户补填。
            ssid = ""
            diagnostics[key] = str(exc)
        except (OSError, RuntimeError) as exc:
            ssid = None
            diagnostics[key] = str(exc)
        suggestions[key] = ssid
    return suggestions, diagnostics


def _auto_ssid(source):
    """按握手 AP 在包内信标中查找信号名；找不到返回空串。"""

    analysis, _pairs = analyze_handshake_cap(str(source))
    if analysis.status in {"none", "partial", "unknown"}:
        raise CaptureImportError(f"{analysis.detail}未导入；请提供含受支持组合的完整原始包，原文件未修改。")
    ap = (analysis.ap or "").upper()
    if not ap:
        return ""
    beacons = extract_beacon_ssids(str(source), bssid=ap)
    return beacons.get(ap, "")


def _import_capture(source, work, order, ssid, warning=None, cancel_event=None):
    """分析 cap 类文件并转出 22000；无组合或缺 SSID 抛 RuntimeError 记因。

    SSID 为空时先按包内信标自动识别一次；仍无（隐藏网络）才要求手动补充。
    """

    ssid = str(ssid or "")
    analysis, _pairs = analyze_handshake_cap(str(source))
    if analysis.status in {"none", "partial", "unknown"}:
        from .capture_import_warning import CaptureImportWarning, import_unverified_capture
        if analysis.status == "partial" and isinstance(warning, CaptureImportWarning):
            return import_unverified_capture(source, work, order, ssid, warning, _pairs, cancel_event)
        raise CaptureImportError(f"{analysis.detail}未导入；原文件未修改。")
    try:
        names = extract_beacon_ssids(str(source))
    except ValueError:
        # 握手结构已通过；名称未知或冲突时允许使用用户确认的目标名称。
        if not ssid or ssid == "__hidden__":
            raise
        names = {}
    if not ssid or ssid == "__hidden__":
        ssid = _auto_ssid(source)
    if not ssid or ssid == "__hidden__":
        raise RuntimeError("目标管理帧中未找到可用 SSID，请手动填写真实名称后重导。")
    bssid = (analysis.ap or "").upper()
    if not _BSSID_RE.fullmatch(bssid):
        match = _BSSID_RE.search(analysis.detail)
        bssid = match.group(0).upper() if match else ""
    out = work / _ascii_work_name(order, ".22000")
    if bssid and ssid:
        names.setdefault(bssid, ssid)
    try:
        write_22000(str(source), names or ssid, "" if names else bssid, out)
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
        repaired = repair_22000_mic(source.read_text(encoding="utf-8-sig"))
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
    try:
        _parse_22000_line(line, number, True)
    except ValueError as exc:
        raise RuntimeError(f"第 {number} 条：{exc}") from exc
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


def _wkp_message_pair(eapol, number):
    """Return an HCCAPX-compatible pair code for a validated EAPOL-Key frame."""

    if len(eapol) < 99 or eapol[1] != 3:
        raise RuntimeError(f"第 {number} 条 EAPOL 类型或长度无效。")
    key_info = int.from_bytes(eapol[5:7], "big")
    acknowledged = bool(key_info & 0x0080)
    installed = bool(key_info & 0x0040)
    secured = bool(key_info & 0x0200)
    if acknowledged:
        if installed:
            # M3 is sent by the AP. The current 22000 admission path only accepts
            # client EAPOL frames because it cannot safely infer a missing SNonce.
            raise RuntimeError(f"第 {number} 条只包含 M3 类 AP EAPOL，无法安全转换，请导出包含 M2/M4 的 WKP。")
        raise RuntimeError(f"第 {number} 条只包含 M1，缺少客户端 MIC，无法用于跑包。")
    return 0x81 if secured else 0x80


def _convert_wkp_record(record, number):
    """Convert one fixed-size EWSA project record through the shared HCCAPX validator."""

    if len(record) != _WKP_RECORD_SIZE:
        raise RuntimeError(f"第 {number} 条不足 {_WKP_RECORD_SIZE} 字节，文件可能截断。")
    if record[:4] != _WKP_MAGIC:
        raise RuntimeError(f"第 {number} 条签名不是 CPWE，不是受支持的 EWSA WKP 记录。")
    ssid_length = record[_WKP_ESSID_LENGTH]
    if not 1 <= ssid_length <= 32:
        raise RuntimeError(f"第 {number} 条信号名长度 {ssid_length} 无效。")
    ssid = record[_WKP_ESSID:_WKP_ESSID + ssid_length]
    eapol_length = int.from_bytes(record[_WKP_EAPOL_LENGTH:_WKP_EAPOL_LENGTH + 4], "little")
    if not 99 <= eapol_length <= 256:
        raise RuntimeError(f"第 {number} 条 EAPOL 长度 {eapol_length} 无效。")
    eapol = record[_WKP_EAPOL:_WKP_EAPOL + eapol_length]
    if int.from_bytes(eapol[2:4], "big") + 4 != eapol_length:
        raise RuntimeError(f"第 {number} 条 EAPOL 长度字段与记录不一致。")
    pair = _wkp_message_pair(eapol, number)
    packed = struct.pack(
        "<4sIBB32sB16s6s32s6s32sH256s",
        b"HCPX", 4, pair, ssid_length, ssid.ljust(32, b"\0"),
        record[_WKP_KEY_VERSION], record[_WKP_MIC:_WKP_MIC + 16],
        record[_WKP_AP:_WKP_AP + 6], record[_WKP_ANONCE:_WKP_ANONCE + 32],
        record[_WKP_STA:_WKP_STA + 6], record[_WKP_SNONCE:_WKP_SNONCE + 32],
        eapol_length, eapol.ljust(256, b"\0"),
    )
    return _convert_hccapx_record(packed, 0, number)


def _import_wkp(source, work, order, cancel_event=None):
    """Convert EWSA WKP records to the shared 22000 representation."""

    size = source.stat().st_size
    if size <= 0 or size % _WKP_RECORD_SIZE:
        raise RuntimeError(f"WKP 文件大小不是 {_WKP_RECORD_SIZE} 字节记录的整数倍，文件可能损坏。")
    lines, name, skipped = [], "", []
    first_ap = b""
    output_bytes = 0
    with source.open("rb") as handle:
        for number in range(1, size // _WKP_RECORD_SIZE + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("WKP 导入已取消，未添加信号。")
            record = handle.read(_WKP_RECORD_SIZE)
            try:
                line, record_name, ap = _convert_wkp_record(record, number)
            except RuntimeError as exc:
                skipped.append(str(exc))
                continue
            output_bytes += len(line) + 1
            if len(lines) >= 20000 or output_bytes > 8 * 1024 * 1024:
                raise RuntimeError("WKP 转换结果超过 20000 条或 8 MiB，请拆分后导入。")
            lines.append(line)
            name = name or record_name
            first_ap = first_ap or ap
    if not lines:
        reason = skipped[0] if skipped else "没有完整记录"
        raise RuntimeError(f"WKP 记录全部无效（{reason}），原文件未修改。")
    out = work / _ascii_work_name(order, ".22000")
    out.write_text("\n".join(lines) + "\n", encoding="ascii")
    note = "WKP 已转换为 22000。"
    if skipped:
        note += f"{len(skipped)} 条记录无效已跳过（{skipped[0]}）。"
    return CrackTarget(hash_file=str(out), source=str(source), mode="22000",
                       ssid=name, bssid=_flat_to_bssid(first_ap.hex()), note=note)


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
    "is_capture_file", "is_supported_file", "supported_file_patterns", "prepare_cap_ssids",
]
