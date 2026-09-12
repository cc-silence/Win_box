"""本地批量转换：完整解析、逐格式处理和同名逐文件原子替换。"""

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
import copy
import math
import os
import shutil
import stat
import tempfile
import time

from modules.capture_services.openwrt.result_converter import safe_result_stem, iter_22000_lines, _PairFrames
from .conversion_capture import capture_records, signal_frame, MAX_CAPTURE_BYTES
from .export_package import _hccapx_record
from .hash_import import _convert_hccapx_record, is_capture_file, is_supported_file
from .hash_records import _parse_22000_line
from .wordlist_operations import WordlistCancelled

RAW_OUTPUT_CONTAINERS = {"cap": "pcap", "pcap": "pcap", "pcapng": "pcapng"}
FORMATS = ("22000", "hccapx", *RAW_OUTPUT_CONTAINERS)
MAX_INPUTS = 1000
MAX_GROUPS = 256
MAX_HASH_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class ConversionRequest:
    """冻结路径与输出选择；probe 只返回能力，不发布结果。"""

    inputs: tuple
    output_dir: str = ""
    formats: tuple = ("22000",)
    probe: bool = False
    timeout_seconds: float = 600
    performance: str = "balanced"


def _identity(path):
    """普通本地文件身份；拒绝设备路径、网络路径和重解析点。"""
    text = str(path.absolute())
    if text.startswith(("\\\\", "//")):
        raise ValueError("仅支持本地普通路径，不支持网络或设备路径。")
    for part in (path, *path.parents):
        if part.is_symlink() or (part.exists() and getattr(part.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("路径包含重解析点，请选择普通本地文件夹。")
    value = path.stat()
    if not path.is_file():
        raise ValueError("输入不是普通文件，请重新选择。")
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns


def _directory_identity(path):
    """复核本地目录及祖先，拒绝链接、junction 与目录替换。"""
    if str(path.absolute()).startswith(("\\\\", "//")):
        raise ValueError("输出目录必须是本地普通目录。")
    for part in (path, *path.parents):
        if part.is_symlink() or (part.exists() and getattr(part.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("输出目录包含重解析点，请重新选择。")
    value = path.stat()
    if not path.is_dir():
        raise ValueError("输出位置不是普通目录。")
    return value.st_dev, value.st_ino


def _publish_file(staged, directory, root, root_identity, directory_identity, check,
                  input_paths, input_identities):
    """同盘暂存原子替换确切目标；拒绝目录、重解析点和整批输入别名。"""
    check()
    if _directory_identity(root) != root_identity or _directory_identity(directory) != directory_identity:
        raise ValueError("输出目录在处理期间被替换，请检查路径。")
    target = directory / staged.name
    if target.resolve() in input_paths:
        raise ValueError(f"结果路径与输入来源相同：{target}；请选择其他输出目录。")
    try:
        existing = target.lstat()
    except FileNotFoundError:
        existing = None
    if existing is not None:
        if target.is_symlink() or getattr(existing, "st_file_attributes", 0) & 0x400:
            raise ValueError("结果名称被重解析点占用，请检查输出目录。")
        if not stat.S_ISREG(existing.st_mode):
            raise ValueError(f"结果位置不是普通文件：{target}；请选择其他输出目录。")
        if (existing.st_dev, existing.st_ino) in input_identities:
            raise ValueError(f"结果文件是输入来源的别名：{target}；请选择其他输出目录。")
    check()
    os.replace(staged, target)
    return str(target)


def _stem(text, fallback="unknown"):
    """复用安全命名，补充 Windows 带扩展名保留字与截断后末尾空白。"""
    name = (text if text == "__hidden__" else safe_result_stem(text, fallback)).rstrip(". ")
    base = name.split(".", 1)[0].upper()
    if base in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                *(f"COM{i}" for i in "123456789\u00b9\u00b2\u00b3"), *(f"LPT{i}" for i in "123456789\u00b9\u00b2\u00b3")}:
        name = "_" + name
    return name[:48].rstrip(". ") or fallback


def _hash_groups(path, hccapx, check):
    """逐条复用严格解析器，坏记录/尾部零头使整个来源失败；精确去重。"""
    groups, total, count = {}, 0, 0
    with path.open("rb") as handle:
        while True:
            check()
            raw = handle.read(393) if hccapx else handle.readline(2049)
            if not raw:
                break
            total += len(raw)
            count += 1
            if total > MAX_HASH_BYTES or count > 20000 or (not hccapx and len(raw) > 2048):
                raise ValueError("哈希输入超过 8 MiB、20000 条或单行 2048 字节上限。")
            if not hccapx and not raw.strip():
                continue
            try:
                line = _convert_hccapx_record(raw, 0, count)[0] if hccapx else raw.decode("ascii").strip()
                line, name, ap = _parse_22000_line(line, count, True)
            except UnicodeError as exc:
                raise ValueError(f"第 {count} 条编码无效，请从原始包重新导出。") from exc
            key = (ap, line.split("*")[5].lower())
            group = groups.setdefault(key, {"name": name, "ap": ap, "lines": {}})
            group["lines"].setdefault(line, None)
            if len(groups) > MAX_GROUPS:
                raise ValueError("单个来源超过 256 个网络，请先缩小输入。")
    if not groups:
        raise ValueError("输入没有有效哈希记录。")
    return list(groups.values())


def _prepare(source, stage, check, report):
    """完整解析并准备有界中间文件，返回分组与每种格式拒绝原因。"""
    reasons = {fmt: "" for fmt in FORMATS}
    if not is_capture_file(source):
        groups = _hash_groups(source, source.suffix.lower() == ".hccapx", check)
        for fmt in RAW_OUTPUT_CONTAINERS:
            reasons[fmt] = "哈希记录不含原始包帧，不能还原 CAP/PCAP/PCAPNG。"
    else:
        groups, handles, counts = {}, OrderedDict(), {}
        written = 0
        try:
            for fmt, section, prefix, raw, frame, tap in capture_records(source, check, report):
                parsed = signal_frame(frame, tap)
                if parsed is None:
                    if report["last_short"]:
                        report["skipped_short"] = report.get("skipped_short", 0) + 1
                    continue
                ap, name, keyframe = parsed
                if ap not in groups:
                    if len(groups) >= MAX_GROUPS:
                        raise ValueError("单个来源超过 256 个网络，请先缩小输入。")
                    groups[ap] = {"name": name, "ap": ap, "names": set(), "lines": {},
                                  "raw": stage / f"network-{len(groups)}.{fmt}", "section": -1, "prefix": 0, "pairs": {}}
                group = groups[ap]
                if name:
                    group["names"].add(name)
                    group["name"] = group["name"] or name
                if keyframe:
                    key = (ap, keyframe["sta"], keyframe["kind"])
                    counts[key] = counts.get(key, 0) + 1
                    if counts[key] > 64 or len(counts) > 2048:
                        raise ValueError("EAPOL 消息数量超过配对预算（每对每类 64 帧），请缩小输入。")
                    entry = group["pairs"].setdefault((ap, keyframe["sta"]), _PairFrames())
                    getattr(entry, keyframe["kind"]).append(keyframe)
                handle = handles.pop(ap, None)
                if handle is None:
                    if len(handles) == 16:
                        handles.popitem(last=False)[1].close()
                    handle = group["raw"].open("ab")
                handles[ap] = handle
                start = group["prefix"] if group["section"] == section else 0
                for header in prefix[start:]:
                    handle.write(header)
                    written += len(header)
                group.update(section=section, prefix=len(prefix))
                handle.write(raw)
                written += len(raw)
                if written > 96 * 1024 * 1024:
                    raise ValueError("拆分中间文件超过 96 MiB 上限。")
        finally:
            for handle in handles.values():
                handle.close()
        if not groups:
            raise ValueError("没有可按网络归属的管理帧或 EAPOL-Key 帧。")
        for output, container in RAW_OUTPUT_CONTAINERS.items():
            if container != fmt:
                reasons[output] = "当前暂不支持此转换：仅保留原容器类型，尚未实现 CAP/PCAP 与 PCAPNG 互转。"
        hash_bytes = hash_count = skipped_hashes = skipped_groups = 0
        unavailable = ""
        for group in groups.values():
            check()
            if len(group["names"]) != 1:
                unavailable = "存在未知/隐藏或冲突 SSID 的网络，无法可靠提取哈希；可仅拆分原容器。"
                skipped_groups += 1
                group.pop("pairs", None)
                continue
            for line in iter_22000_lines(group["pairs"], group["name"], check):
                try:
                    line = _parse_22000_line(line, hash_count + 1, True)[0]
                except ValueError as exc:
                    skipped_hashes += 1
                    unavailable = str(exc)
                    continue
                if line in group["lines"]:
                    continue
                hash_bytes += len(line) + 1
                hash_count += 1
                if hash_bytes > MAX_HASH_BYTES or hash_count > 20000:
                    raise ValueError("提取记录超过 8 MiB 或 20000 条上限，请缩小输入。")
                group["lines"][line] = None
            if not group["lines"]:
                skipped_groups += 1
                unavailable = unavailable or "需要有效 M1+M2、M2+M3 或 PMKID。"
            group.pop("pairs", None)
        if not hash_count:
            reasons["22000"] = f"没有可转换组合：{unavailable}"
        elif skipped_hashes or skipped_groups:
            report["warnings"].append(f"哈希提取保留 {hash_count} 条严格有效记录，跳过 {skipped_hashes} 个无效候选组合；"
                                      f"{skipped_groups} 个网络没有可用哈希，仅可保留其原始记录。")
        report.update(hash_records=hash_count, skipped_hash_candidates=skipped_hashes, networks_without_hash=skipped_groups)
        groups = list(groups.values())
    reasons["hccapx"] = reasons["22000"]
    if not reasons["hccapx"]:
        for group in groups:
            for line in group["lines"]:
                check()
                try:
                    _hccapx_record(line)
                except ValueError as exc:
                    reasons["hccapx"] = str(exc)
                    break
            if reasons["hccapx"]:
                break
    return groups, reasons


def run_conversion(request, cancel, progress):
    """逐来源完整解析后按格式发布，失败/取消保留所有已提交文件。"""
    started = time.monotonic()
    if not math.isfinite(request.timeout_seconds) or not 0 <= request.timeout_seconds <= 600:
        raise ValueError("转换期限必须为 0-600 秒的有限数值。")
    deadline = started + request.timeout_seconds
    last_progress = started - 1
    index = source_size = 0
    phase = "完整预检" if request.probe else "实际转换中"

    def check():
        nonlocal last_progress
        if cancel.is_set():
            raise WordlistCancelled("转换已取消。")
        now = time.monotonic()
        if now >= deadline:
            raise TimeoutError("转换达到总期限，请缩小输入后重试。")
        if now - last_progress >= 0.75:
            last_progress = now
            progress(dict(phase=phase, current=max(0, index - 1), total=len(request.inputs),
                          detail=f"第 {index} 个来源；来源大小 {source_size} 字节；耗时 {now - started:.1f} 秒"))

    if not request.inputs or len(request.inputs) > MAX_INPUTS:
        raise ValueError("请选择 1-1000 个本地输入文件。")
    if not request.probe and (not request.formats or any(fmt not in FORMATS for fmt in request.formats)):
        raise ValueError("请选择已支持的输出格式。")
    root = Path(request.output_dir).absolute() if request.output_dir else None
    if not request.probe:
        if root is None or len(str(root)) > 100:
            raise ValueError("输出目录为空或过长，请选择不超过 100 字符的本地目录。")
        if str(root).startswith(("\\\\", "//")):
            raise ValueError("输出目录必须是本地普通目录。")
        for part in (root, *root.parents):
            if part.is_symlink() or (part.exists() and getattr(part.lstat(), "st_file_attributes", 0) & 0x400):
                raise ValueError("输出目录包含重解析点，请重新选择。")
        root.mkdir(parents=True, exist_ok=True)
        root_identity = _directory_identity(root)
    results, files, seen = [], [], set()
    saved_paths, input_paths, input_identities = set(), set(), set()
    input_errors = {}
    state = "completed"
    for index, raw in enumerate(request.inputs, 1):
        source_size = 0
        source = Path(raw)
        report = {"warnings": []}
        row = {"source": str(source), "source_index": index, "status": "failed", "detail": "", "formats": {},
               "format_results": {}, "output_dir": "", "files": (), "capture_stats": report}
        stage = None
        stage_identity = None
        try:
            check()
            if index == 1 and not request.probe:
                # 首次发布前保护尚未处理的来源；坏来源继续逐来源报告。
                for path in map(Path, request.inputs):
                    check()
                    input_paths.add(Path(os.path.abspath(path)))
                    try:
                        input_identities.add(_identity(path)[:2])
                        input_paths.add(path.resolve())
                    except (OSError, ValueError) as exc:
                        input_errors[path] = exc
            if source in input_errors:
                raise input_errors[source]
            if not is_supported_file(source):
                raise ValueError("不支持的格式；HCCAP 未提供经过验证的解析器。")
            identity = _identity(source)
            source_size = identity[2]
            if identity[:2] in seen:
                raise ValueError("来源重复或为同一文件的硬链接。")
            seen.add(identity[:2])
            limit = MAX_CAPTURE_BYTES if is_capture_file(source) else MAX_HASH_BYTES
            if not 0 < identity[2] <= limit:
                raise ValueError(f"输入为空或超过 {limit // (1024 * 1024)} MiB 上限，请缩小文件。")
            stage = Path(tempfile.mkdtemp(prefix=".conversion-", dir=root if not request.probe else None))
            stage_identity = _directory_identity(stage)
            groups, reasons = _prepare(source, stage, check, report)
            row["formats"] = reasons
            row["groups"] = len(groups)
            check()
            if _identity(source) != identity:
                raise ValueError("来源在处理期间发生变化，请停止外部写入后重试。")
            if not request.probe:
                output_stage = stage / "outputs"
                output_stage.mkdir()
                names, used_stems = [], set()
                groups.sort(key=lambda group: (group["ap"], group["name"]))
                for group in groups:
                    base = _stem(group["name"], "隐藏信号")
                    stem, number = base, 1
                    while stem.casefold() in used_stems:
                        number += 1
                        stem = f"{base} ({number})"
                    used_stems.add(stem.casefold())
                    names.append(stem)
                directory = root / _stem(source.stem)
                directory_identity = None
                row["format_results"] = {fmt: {"status": "not_started", "reason": reasons[fmt],
                                               "files": (), "skipped_networks": 0}
                                         for fmt in dict.fromkeys(request.formats)}
                for fmt in dict.fromkeys(request.formats):
                    outcome = row["format_results"][fmt]
                    outcome["status"] = "running"
                    if reasons[fmt]:
                        outcome["status"] = "skipped"
                        continue
                    for group, stem in zip(groups, names):
                        try:
                            check()
                            if fmt not in RAW_OUTPUT_CONTAINERS and not group["lines"]:
                                outcome["skipped_networks"] += 1
                                continue
                            destination = output_stage / f"{stem}.{fmt}"
                            if fmt in RAW_OUTPUT_CONTAINERS:
                                # 同时选择 CAP/PCAP 时复用同一分网络容器，分别输出扩展名。
                                with group["raw"].open("rb") as source_data, destination.open("xb") as handle:
                                    while True:
                                        check()
                                        chunk = source_data.read(64 * 1024)
                                        if not chunk:
                                            break
                                        handle.write(chunk)
                            else:
                                with destination.open("xb") as handle:
                                    for line in group["lines"]:
                                        check()
                                        handle.write(_hccapx_record(line) if fmt == "hccapx" else (line + "\n").encode("ascii"))
                            if not destination.stat().st_size:
                                raise ValueError("转换未产生有效内容。")
                            if _identity(source) != identity:
                                raise ValueError("来源在处理期间发生变化，请停止外部写入后重试。")
                            if _directory_identity(root) != root_identity:
                                raise ValueError("输出目录在处理期间被替换。")
                            if directory_identity is None:
                                directory.mkdir(exist_ok=True)
                                directory_identity = _directory_identity(directory)
                            saved = _publish_file(destination, directory, root, root_identity, directory_identity, check,
                                                  input_paths, input_identities)
                            row["output_dir"] = str(directory)
                            row["files"] += (saved,)
                            outcome["files"] += (saved,)
                            if Path(saved) not in saved_paths:
                                saved_paths.add(Path(saved))
                                files.append(saved)
                            row["status"] = "publishing"
                            progress(dict(phase="文件已保存", current=index - 1, total=len(request.inputs),
                                          detail=f"已保存 {len(files)} 个文件。", source_result=copy.deepcopy(row)))
                        except (WordlistCancelled, TimeoutError):
                            outcome["status"] = "cancelled" if cancel.is_set() else "failed"
                            raise
                        except (OSError, ValueError, RuntimeError) as exc:
                            outcome["status"] = "failed"
                            outcome["reason"] += f"{stem}：{exc}；"
                    if outcome["status"] != "failed":
                        outcome["status"] = "partial" if outcome["skipped_networks"] else "completed"
            check()
            row.update(status="ready" if request.probe else "completed",
                       detail=f"{len(groups)} 个网络；" + ("能力检查完成。" if request.probe else f"已保存 {len(row['files'])} 个文件。"))
            if not request.probe:
                if any(value["status"] != "completed" for value in row["format_results"].values()):
                    row["status"] = "partial" if row["files"] else "failed"
                if not row["files"]:
                    row["status"] = "failed"
        except WordlistCancelled:
            row.update(status="cancelled", detail=f"已取消；此来源已保存 {len(row['files'])} 个文件，全部保留。")
            state = "cancelled"
        except TimeoutError as exc:
            row.update(status="failed", detail=str(exc))
            state = "failed"
        except OSError as exc:
            row.update(status="failed", detail=f"文件读写失败：{exc} 请检查对象路径、目录权限和可用空间。")
        except (ValueError, RuntimeError) as exc:
            row.update(status="failed", detail=f"{exc} 请核对来源内容或重新导出受支持的文件。")
        except Exception as exc:
            row.update(status="failed", detail=f"转换内部错误（{type(exc).__name__}）：{exc}；已保存文件保留。")
            for outcome in row["format_results"].values():
                if outcome["status"] == "running":
                    outcome.update(status="failed", reason=row["detail"])
            raise
        finally:
            for fmt, outcome in row["format_results"].items():
                if outcome["reason"]:
                    label = {"skipped": "已跳过", "failed": "失败", "not_started": "未处理"}.get(outcome["status"], outcome["status"])
                    row["detail"] += f" {fmt} {label}：{outcome['reason']}"
            if report.get("snaplen_short"):
                report["warnings"].append(f"含 {report['snaplen_short']} 条短捕获记录（捕获长度小于原包长度，非文件损坏）；"
                                          f"其中 {report.get('skipped_short', 0)} 条无法归属或解析，已跳过；未补齐任何字节。")
            row["warnings"] = tuple(report["warnings"])
            if row["warnings"]:
                row["detail"] += " " + " ".join(row["warnings"])
                if row["status"] in ("ready", "completed"):
                    row["status"] = "partial"
            if stage is not None:
                try:
                    if _directory_identity(stage) != stage_identity:
                        raise OSError("暂存目录身份变化，未清理。")
                    shutil.rmtree(stage)
                except (OSError, ValueError) as exc:
                    row.update(status="failed", detail=row["detail"] + f" 暂存清理失败：{stage}（{type(exc).__name__}）。")
            results.append(row)
            progress(dict(phase="来源结果", current=index, total=len(request.inputs), detail=f"{source.name}：{row['detail']}", source_result=copy.deepcopy(row)))
        if state in ("cancelled", "failed"):
            break
    if state == "completed" and any(row["status"] == "failed" for row in results):
        state = "partial" if files else "failed"
    if state == "completed" and any(row["status"] == "partial" for row in results):
        state = "partial"
    if not request.probe and state == "completed" and not files:
        state = "failed"
    return {"state": state, "sources": tuple(results), "files": tuple(files),
            "output_dir": str(root or ""), "probe": request.probe,
            "unprocessed": len(request.inputs) - len(results), "elapsed_seconds": time.monotonic() - started}
