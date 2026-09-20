"""字典 CPU 引擎；由常驻服务在后台调用，不依赖 Qt。

带 BOM 的 Unicode 严格转 UTF-8 比较键，无 BOM 按 bytes 精确比较。
空行是有效密码；末行独立 CR、空格、大小写和任意非文本字节均保留。
去重输出使用 LF，字面末尾 CR 额外加 CRLF 以可逆读取；顺序不保证。
拆分保留全部原始字节，支持任意长度行；空文件不生成分片。
memory_mb 是引擎工作数据预算（至少 16 MiB），不含解释器/调用方基线内存。
自动去重优先保留大文件中的密码，同大小按输入顺序；每个来源都有独立输出。
"""

from contextlib import closing, contextmanager, ExitStack
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import date
import hashlib
import math
import os
import re
from pathlib import Path
import shutil
import stat
import struct
import tempfile
import time
import uuid

from .progress_metrics import format_duration_hms


_CHUNK = 64 * 1024
_MAX_LINE = 1024 * 1024
_FANOUT = 32
_MAX_RECORDS = 1_000_000
_MAX_DEPTH = 32
_MAX_PARTS = 10000
_UTF8_BOM = b"\xef\xbb\xbf"
_HEADER = struct.Struct("<QI")
_CHINESE = re.compile(r"[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ee5f\U00030000-\U0003347f]")


@dataclass(frozen=True)
class WordlistRequest:
    """后台请求；size 的 split_value 为字节，parts 为每个输入的份数。"""

    operation: str
    inputs: tuple[str, ...]
    output_dir: str = ""
    memory_mb: int = 512
    split_mode: str = "parts"
    split_value: int = 2
    timeout_seconds: int = 86400
    target: str = ""
    targets: tuple[str, ...] = ()
    compare_inner_dedup: bool = False
    dedup_prefer_large: bool = True
    performance: str = "balanced"
    filter_length: bool = False
    min_length: int = 8
    max_length: int = 64
    filter_chinese: bool = False
    resume_dir: str = ""
    save_removed: bool = False


class WordlistCancelled(InterruptedError):
    """合作取消；引擎清理自己创建的暂存目录后抛出。"""


class WordlistEncodingError(ValueError):
    """当前记录无法可靠解码；自动/合并去重仅跳过这一行。"""


class WordlistSourceMissing(FileNotFoundError):
    """明确来自输入读取的缺失错误，不与输出及检查点写入失败混淆。"""


class _Control:
    """统一检查取消/期限，节流中文进度；不向回调发送记录内容。"""

    def __init__(self, request, event, callback):
        self.started = time.monotonic()
        self.elapsed_before = 0.0
        self.deadline = self.started + request.timeout_seconds
        self.event = event
        self.callback = callback
        self.phase = ""
        self.last = float("-inf")
        self.skipped_sources = []
        self.source_aliases = {}
        self.line_issues = {}
        self.allow_missing_sources = request.operation in ("auto", "merge", "filter")
        self.recovery_note = ""
        self._eta = None
        self._stage_history = {}
        self.line_statistics = None

    @property
    def elapsed_seconds(self):
        """同一任务已保存耗时加本次实际运行时间，不包含暂停和退出间隔。"""
        return self.elapsed_before + max(0.0, time.monotonic() - self.started)

    def skip_source(self, path, reason):
        """记录来源级跳过原因，完成时统一告知，不回显密码正文。"""
        record = dict(path=str(path), reason=str(reason))
        if record not in self.skipped_sources:
            self.skipped_sources.append(record)

    def check(self):
        if self.event is not None and self.event.is_set():
            raise WordlistCancelled("字典任务已取消。")
        if time.monotonic() >= self.deadline:
            raise TimeoutError("字典任务超过期限；请提高超时或缩小输入后重试。")

    def milestone(self, event, **fields):
        """只在文件或任务边界发出一次事件；不夹带逐行进度或密码内容。"""
        self.check()
        if self.callback is not None:
            self.callback(dict(milestone=dict(event=event, **fields)))

    def begin_eta(self, phase, total):
        """阶段内仅计本次尚待处理的工作量；恢复和计划变化后重新采样。"""
        if phase:
            self._stage_history.setdefault(phase, None)
        self._eta = (phase, max(0, total), time.monotonic())

    def report(self, phase, current=0, total=0, detail="", force=False, eta_current=None):
        # 阶段记录随下一次快照发送；短阶段不丢失，也不绕过进度节流。
        if phase:
            self._stage_history.setdefault(phase, None)
        now = time.monotonic()
        if phase == "完成" or now - self.last >= 0.75:
            self.check()
            self.phase, self.last = phase, now
            if self.callback is not None:
                if self._eta is not None and self._eta[0] == phase and eta_current is not None:
                    _, work_total, started = self._eta
                    elapsed = now - started
                    done = max(0, min(work_total, eta_current))
                    scope = {"去重中": "去重阶段", "准备分区": "分区读取阶段", "分区去重": "分区去重阶段", "保存结果": "写出阶段"}.get(phase, phase)
                    if done > 0 and elapsed >= 0.75:
                        seconds = math.ceil((work_total - done) * elapsed / done)
                        remaining = f"{scope}剩余约 {format_duration_hms(seconds)}"
                    else:
                        remaining = f"{scope}剩余时间：正在估算"
                    if phase in ("去重中", "准备分区", "分区去重"):
                        remaining += "（不含结果写出）"
                    detail = f"{remaining}\n{detail}"
                if self.line_statistics is not None:
                    from .wordlist_progress_stats import format_line_statistics
                    detail += "\n" + format_line_statistics(self.line_statistics())
                self.callback(dict(phase=phase, stages=tuple(self._stage_history), current=int(current), total=int(total),
                                   detail=f"{detail}\n耗时 {format_duration_hms(self.elapsed_before + now - self.started)}".lstrip("\n")))
            self.check()


def _plain_path(path):
    """拒绝路径链中的符号链接/重解析点，避免写入或清理链接目标。"""
    path = Path(os.path.abspath(path))
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"路径含链接或重解析点：{item}；请选择实际文件/目录。")
    return path


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _source(item):
    """为来源文件缺失加类型边界，调用方不得吞掉其他位置的文件错误。"""
    try:
        with _checked_source(item) as stream:
            yield stream
    except FileNotFoundError as exc:
        raise WordlistSourceMissing(exc.errno, str(exc), str(item[0])) from exc


@contextmanager
def _checked_source(item):
    """每次打开及读完核对来源身份和时间，输入变化时停止发布。"""
    path, expected = item
    _plain_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or _signature(info) != expected:
        raise ValueError(f"输入已变化：{path}；请停止修改该文件并重新执行。")
    with path.open("rb", buffering=_CHUNK) as stream:
        if _signature(os.fstat(stream.fileno())) != expected:
            raise ValueError(f"输入身份已变化：{path}；请重新选择文件。")
        yield stream
        if _signature(os.fstat(stream.fileno())) != expected or _signature(path.stat()) != expected:
            raise ValueError(f"读取期间输入已变化：{path}；请重新执行。")


def _compare_target_raws(request):
    """合并新多目标与旧单目标字段，去重保序；只读请求不做路径解析。"""
    raws = [raw for raw in (request.targets if isinstance(request.targets, (list, tuple)) else ())
            if isinstance(raw, str) and raw.strip()]
    if isinstance(request.target, str) and request.target.strip() and request.target not in raws:
        raws.append(request.target)
    return tuple(dict.fromkeys(raws))


def _validate(request, control):
    """后台验证输入路径、身份及参数；不读取字典内容。"""
    if request.operation not in ("merge", "concatenate", "auto", "split", "compare", "filter"):
        raise ValueError("operation 必须为 merge、concatenate、auto、split、compare 或 filter。")
    if request.performance not in ("low", "balanced", "high"):
        raise ValueError("性能档位无效；请选择节能、标准或高性能。")
    if type(request.filter_length) is not bool or type(request.filter_chinese) is not bool:
        raise ValueError("密码过滤开关必须为布尔值。")
    if type(request.save_removed) is not bool:
        raise ValueError("核对文件开关必须为布尔值。")
    if request.save_removed and request.operation not in ("auto", "merge", "compare", "filter"):
        raise ValueError("保存移除内容仅适用于去重或字典过滤。")
    if request.filter_length or request.filter_chinese:
        if request.operation not in ("merge", "auto", "compare", "filter"):
            raise ValueError("密码过滤仅适用于去重或字典过滤。")
    if request.filter_length and (type(request.min_length) is not int or type(request.max_length) is not int
            or not 0 <= request.min_length <= request.max_length <= _MAX_LINE):
        raise ValueError("位数范围无效：需满足 0 <= 小于阈值 <= 大于阈值 <= 1048576。")
    if type(request.memory_mb) is not int or request.memory_mb < 16:
        raise ValueError("memory_mb 必须为至少 16 的整数；请提高工作内存预算。")
    if not request.inputs or not isinstance(request.inputs, tuple):
        raise ValueError("inputs 必须为非空文件路径元组。")
    if request.operation == "split":
        if request.split_mode not in ("parts", "size") or type(request.split_value) is not int or request.split_value < 1:
            raise ValueError("拆分模式必须为 parts/size，split_value 必须为正整数。")
        if request.split_mode == "parts" and request.split_value > _MAX_PARTS:
            raise ValueError("每个输入最多拆分 10000 份；请减少份数。")
    if type(getattr(request, "compare_inner_dedup", False)) is not bool:
        raise ValueError("内部去重开关必须为布尔值。")
    if getattr(request, "compare_inner_dedup", False) and request.operation != "compare":
        raise ValueError("目标内部去重仅适用于字典对比。")
    if type(getattr(request, "dedup_prefer_large", True)) is not bool:
        raise ValueError("去重优先级必须为布尔值。")
    compare_targets = _compare_target_raws(request) if request.operation == "compare" else ()
    if request.operation == "compare" and not compare_targets:
        raise ValueError("目标字典为空，请添加至少一个要过滤并另存结果的字典文件。")
    identities, groups = set(), []
    source_groups = (request.inputs, compare_targets) if request.operation == "compare" else (request.inputs,)
    total = sum(map(len, source_groups))
    checked = 0
    for group in source_groups:
        items = []
        for raw in group:
            control.report("校验输入", checked, total)
            if not isinstance(raw, str) or not raw:
                raise ValueError("输入路径必须为非空字符串；请重新选择文件。")
            path = _plain_path(raw)
            try:
                info = path.stat()
            except FileNotFoundError:
                if request.operation not in ("auto", "merge", "filter"):
                    raise
                control.skip_source(path, "文件不存在或网络路径当前不可用。")
                checked += 1
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"输入不是普通文件：{path}；请选择普通文件。")
            identity = info.st_dev, info.st_ino
            path_key = os.path.normcase(os.path.abspath(path))
            if (identity in identities or path_key in identities) and request.operation != "compare":
                raise ValueError(f"输入身份重复（包括硬链接）：{path}；请移除重复来源。")
            identities.add(identity)
            identities.add(path_key)
            item = path, _signature(info)
            items.append(item)
            checked += 1
        groups.append(items)
    control.report("校验输入", total, total, force=True)
    return groups


def _records(item, control):
    from .wordlist_encoding import raw_records
    with closing(raw_records(item, control)) as records:
        for key, raw in records:
            yield key


def _bucket(record, depth):
    # 第一层使用 CPython 的 bytes 哈希；递归改用独立盐以打散偏斜。
    if depth == 0:
        return hash(record) % _FANOUT
    digest = hashlib.blake2b(record, digest_size=8, person=depth.to_bytes(8, "little")).digest()
    return int.from_bytes(digest, "little") % _FANOUT


def _partition(records, folder, depth, control):
    """按内容哈希批量缓冲写分区；标签不参与哈希，碰撞仍作完整字节比较。"""
    paths = {}
    with ExitStack() as stack:
        streams = {}
        consumed = 0
        for number, (tag, record) in enumerate(records, 1):
            consumed += len(record)
            control.report("哈希分区", number, detail=f"已读 {consumed} 内容字节；分区层级 {depth + 1}")
            bucket = _bucket(record, depth)
            if bucket not in streams:
                path = folder / f"bucket-{uuid.uuid4().hex}.tmp"
                streams[bucket] = stack.enter_context(path.open("xb", buffering=_CHUNK))
                paths[bucket] = path
            stream = streams[bucket]
            stream.write(_HEADER.pack(tag, len(record)))
            stream.write(record)
    return list(paths.values())


def _spool_records(path, control):
    with path.open("rb", buffering=_CHUNK) as stream:
        while True:
            control.check()
            header = stream.read(_HEADER.size)
            if not header:
                return
            if len(header) != _HEADER.size:
                raise ValueError("暂存分区格式异常；请检查磁盘后重试。")
            tag, length = _HEADER.unpack(header)
            if length > _MAX_LINE:
                raise ValueError("暂存记录长度异常；请检查磁盘后重试。")
            record = stream.read(length)
            if len(record) != length:
                raise ValueError("暂存记录不完整；请检查磁盘后重试。")
            yield tag, record


def _deduplicate(groups, folder, outputs, request, control, counts):
    """预算内保留精确键；溢出后释放字典并递归重分区，不用指纹判等。"""
    items = list(enumerate(groups[0]))
    if request.operation in ("auto", "merge"):
        prefer_large = bool(getattr(request, "dedup_prefer_large", True))
        items.sort(key=lambda entry: (-entry[1][1][2] if prefer_large else entry[1][1][2]))
    from .wordlist_sources import unique_sources
    items = unique_sources(items, control, counts)
    filtering = request.filter_length or request.filter_chinese
    from .wordlist_source_policy import skip_group
    invalid = set()
    if filtering:
        counts["filtered_lines"] = 0

    def incoming():
        # 分区与递归均保持读入顺序；首个精确键的来源就是冻结优先级的赢家。
        for position, (index, item, multiplicity) in enumerate(items):
            baseline = counts.copy()
            try:
                with closing(_records(item, control)) as records:
                    for line_number, record in enumerate(records, 1):
                        counts["input_lines"] += multiplicity
                        if filtering:
                            control.report("筛选密码", counts["input_lines"], detail=f"已按规则过滤 {counts['filtered_lines']} 行")
                        if not _accept_record(record, request, item[0], line_number, control, counts, multiplicity):
                            continue
                        # 合并也保留真实来源标签，坏文件不能抢占正常文件的密码键。
                        yield index, record
            except WordlistSourceMissing as exc:
                counts.clear()
                counts.update(baseline)
                control.line_issues.pop(str(item[0]), None)
                rejected, retries = skip_group(index, groups[0], control, counts, exc)
                invalid.update(rejected)
                items[position + 1:position + 1] = retries

    # 保留读写缓冲、最大行及临时 bytes 的余量；每键 256 含对象、哈希表
    # 扩容峰值和分配器开销；另有限制记录数，避免短行耗尽内存。
    budget = (request.memory_mb * 1024 * 1024 - 8 * 1024 * 1024) // 2
    cap = min(_MAX_RECORDS, budget // 256)
    with closing(incoming()) as records:
        pending = [(path, 1) for path in _partition(records, folder, 0, control)]
    streams = OrderedDict()
    started_outputs, marked_outputs = set(), set()
    from .wordlist_encoding import BOMS, validate_marked_output
    deferred = folder / "leading-markers.tmp"

    def write_record(tag, record):
        if tag not in streams:
            if len(streams) >= 16:
                streams.popitem(last=False)[1].close()
            streams[tag] = outputs[tag].open("ab", buffering=_CHUNK)
        streams.move_to_end(tag)
        if tag not in started_outputs:
            if any(record.startswith(bom) for bom, _, _ in BOMS):
                streams[tag].write(_UTF8_BOM)
                marked_outputs.add(tag)
            started_outputs.add(tag)
        streams[tag].write(record)
        # 读取器只移除 LF 前的一个 CR，额外 CR 保留密码自己的末尾 CR。
        streams[tag].write(b"\r\n" if record.endswith(b"\r") else b"\n")

    postponed = None
    try:
        postponed = deferred.open("xb", buffering=_CHUNK)
        while pending:
            path, depth = pending.pop()
            control.report("精确去重", detail=f"待处理分区 {len(pending) + 1}", force=True)
            unique, used, overflow = {}, 0, False
            with closing(_spool_records(path, control)) as records:
                for tag, record in records:
                    if tag in invalid:
                        continue
                    control.report("精确去重", counts["output_lines"], counts["input_lines"])
                    if record not in unique:
                        cost = len(record) + 256
                        if len(unique) >= cap or used + cost > budget:
                            overflow = True
                            break
                        unique[record] = tag
                        used += cost
            if overflow:
                unique.clear()
                if depth >= _MAX_DEPTH:
                    raise ValueError("哈希分区持续偏斜，无法在预算内完成；请提高 memory_mb 后重试。")
                with closing(_spool_records(path, control)) as records:
                    children = _partition(records, folder, depth, control)
                pending.extend((child, depth + 1) for child in children)
            else:
                for record, tag in unique.items():
                    if request.operation == "merge":
                        tag = 0
                    control.report("写入结果", counts["output_lines"], counts["input_lines"])
                    if tag >= len(outputs):
                        raise ValueError("暂存来源编号异常；请检查磁盘后重试。")
                    if tag not in started_outputs and any(record.startswith(bom) for bom, _, _ in BOMS):
                        postponed.write(_HEADER.pack(tag, len(record)))
                        postponed.write(record)
                    else:
                        write_record(tag, record)
                    counts["output_lines"] += 1
                unique.clear()
            path.unlink()
        postponed.close()
        with closing(_spool_records(deferred, control)) as records:
            for tag, record in records:
                write_record(tag, record)
        deferred.unlink()
    finally:
        if postponed is not None:
            postponed.close()
        with ExitStack() as cleanup:
            for stream in streams.values():
                cleanup.callback(stream.close)
    # 显式 UTF-8 头不能伪装任意二进制为文本；存在歧义且无法严格表示时拒绝发布。
    for tag in marked_outputs:
        validate_marked_output(outputs[tag], control)


def _note_line_issue(kind, path, line_number, control, counts, multiplicity):
    counts[kind] = counts.get(kind, 0) + multiplicity
    detail = control.line_issues.setdefault(str(path), dict(skipped_lines=0, legacy_lines=0, sample_lines=[]))
    detail[kind] += 1
    if kind == "skipped_lines" and len(detail["sample_lines"]) < 10:
        detail["sample_lines"].append(line_number)


def _accept_record(record, request, path, line_number, control, counts, multiplicity=1):
    """一行一个错误边界；不结束读取器，不撤销同一字典内的其他密码。"""
    try:
        if record is None:
            raise WordlistEncodingError("当前行与文件声明的编码不符。")
        if request.filter_length or request.filter_chinese:
            legacy = (None if record.isascii() and not record.startswith(b"$HEX[") else
                      lambda: _note_line_issue("legacy_lines", path, line_number, control, counts, multiplicity))
            if _filtered(record, request, path, line_number, legacy):
                counts["filtered_lines"] = counts.get("filtered_lines", 0) + multiplicity
                return False
    except WordlistEncodingError:
        _note_line_issue("skipped_lines", path, line_number, control, counts, multiplicity)
        return False
    return True


def _filtered(record, request, path, line_number, legacy_callback=None):
    """按字符过滤并保留原字节；去重可兼容读取 GB18030，其他调用维持严格模式。"""
    value = record
    if value.startswith(b"$HEX["):
        if not re.fullmatch(rb"\$HEX\[(?:[0-9a-fA-F]{2})*\]", value):
            raise WordlistEncodingError(f"{path} 第 {line_number} 行的 $HEX 表示无效；请修正后再启用字符过滤。")
        value = bytes.fromhex(value[5:-1].decode("ascii"))
    if value.isascii():
        length, chinese = len(value), False
    else:
        try:
            text = value.decode("utf-8")
        except UnicodeError:
            if legacy_callback is None:
                raise WordlistEncodingError(f"{path} 第 {line_number} 行不是有效 UTF-8。") from None
            try:
                text = value.decode("gb18030", errors="strict")
            except UnicodeError:
                raise WordlistEncodingError(f"{path} 第 {line_number} 行无法按 UTF-8 或 GB18030 解码。") from None
            # 仅解读字符规则，比较与输出仍使用原始字节，绝不猜测后改写密码。
            legacy_callback()
        length = len(text)
        chinese = request.filter_chinese and _CHINESE.search(text) is not None
    return (request.filter_length and not request.min_length <= length <= request.max_length) or chinese


def _split(item, index, folder, request, control, counts):
    from .wordlist_split import split_file
    return split_file(item, index, folder, request, control, counts)


def _dedup_output_paths(folder, sources, prefix="去重"):
    """保留原始文件名和扩展名；同批同名来源用可读编号避免覆盖。"""
    outputs, used = [], set()
    for source in sources:
        source = Path(source)
        name = f"{prefix}_{source.name}"
        number = 2
        while name.casefold() in used:
            name = f"{prefix}_{source.stem} ({number}){source.suffix}"
            number += 1
        used.add(name.casefold())
        outputs.append(folder / name)
    return outputs


def run_wordlist_operation(request, cancel_event, progress_callback) -> dict:
    """执行冻结请求 API，返回结果目录/文件、行数、字节数和耗时。

    调用方负责后台线程；回调接收 phase/current/total/detail，不含密码。
    完成前仅写独占暂存目录，最后一次重命名发布。失败/取消清理自己的暂存。
    取消抛 WordlistCancelled，超时抛 TimeoutError，输入/磁盘错误直接上抛。
    output_dir 必填；可创建目标父目录，但失败时保留该公共目录。
    """
    if not isinstance(request, WordlistRequest):
        raise TypeError("request 必须为 WordlistRequest。")
    if (isinstance(request.timeout_seconds, bool) or not isinstance(request.timeout_seconds, (int, float))
            or not math.isfinite(request.timeout_seconds) or request.timeout_seconds <= 0):
        raise ValueError("timeout_seconds 必须为有限正数。")
    if request.resume_dir:
        from .wordlist_resume import run_resumable
        return run_resumable(request, cancel_event, progress_callback)
    if request.operation in ("compare", "filter"):
        from .wordlist_resume import run_resumable
        from .wordlist_resume import discard_checkpoint
        if not request.output_dir or not request.output_dir.strip():
            raise ValueError("output_dir 不能为空；请选择输出目录。")
        owned = replace(request, resume_dir=str(Path(request.output_dir) / (".wordlist-resume-" + uuid.uuid4().hex)))
        try:
            return run_resumable(owned, cancel_event, progress_callback)
        finally:
            marker = Path(owned.resume_dir) / "owner.json"
            if marker.is_file() or marker.with_suffix(".recovery.json").is_file():
                discard_checkpoint(owned)
    if request.save_removed and request.operation in ("auto", "merge"):
        from .wordlist_resume import run_resumable, discard_checkpoint
        owned = replace(request, resume_dir=str(Path(request.output_dir) / (".wordlist-resume-" + uuid.uuid4().hex)))
        try:
            return run_resumable(owned, cancel_event, progress_callback)
        finally:
            if Path(owned.resume_dir).is_dir():
                discard_checkpoint(owned)
    control = _Control(request, cancel_event, progress_callback)
    if request.operation in ("merge", "auto"):
        control.report("去重中", detail="检查重复文件；先校验来源，再按实际字节大小筛选候选。")
    groups = _validate(request, control)
    if not isinstance(request.output_dir, str) or not request.output_dir.strip():
        raise ValueError("output_dir 不能为空；请选择输出目录。")
    parent = _plain_path(request.output_dir)
    parent.mkdir(parents=True, exist_ok=True)
    _plain_path(parent)
    if not parent.is_dir():
        raise ValueError(f"输出不是目录：{parent}；请选择可写目录。")
    input_bytes = sum(item[1][2] for group in groups for item in group)
    # 定长来源/长度头会使空行输入膨胀；递归同时保留父/子分区。
    estimate = input_bytes * (3 if request.operation == "concatenate" else 1 if request.operation == "split" else 27)
    free = 0
    try:
        free = shutil.disk_usage(parent).free
    except OSError:
        detail = "无法查询剩余空间；请确认磁盘可容纳结果及暂存。"
    else:
        detail = ("磁盘空间预估不足；去重率和递归深度会影响实际占用。"
                  if free < estimate else "空间为估算值，实际写入仍可能失败。")
    control.report("检查磁盘", min(free, estimate), estimate, detail, force=True)
    stage = Path(tempfile.mkdtemp(prefix=".wordlist-", dir=parent))
    stage_identity = _signature(stage.stat())[:2]
    counts = dict(input_lines=0, output_lines=0, skipped_lines=0)
    try:
        if request.operation == "concatenate":
            from .wordlist_encoding import concatenate
            files = [stage / f"合并_{date.today():%Y%m%d}.txt"]
            concatenate(groups[0], files[0], control, counts)
        elif request.operation == "split":
            files = []
            for index, item in enumerate(groups[0], 1):
                files.extend(_split(item, index, stage, request, control, counts))
        else:
            names = ([Path("合并字典.txt")] if request.operation == "merge" and len(groups[0]) > 1
                     else [item[0] for item in groups[0]])
            files = _dedup_output_paths(stage, names)
            for index, output in enumerate(files):
                control.report("准备输出", index, len(files))
                with output.open("xb"):
                    pass
            _deduplicate(groups, stage, files, request, control, counts)
            from .wordlist_source_policy import skipped_paths
            skipped = skipped_paths(control)
            excluded = ([path for item, path in zip(groups[0], files) if str(item[0]) in skipped]
                        if request.operation == "auto" else
                        files[:] if all(str(item[0]) in skipped for item in groups[0]) else [])
            for path in excluded:
                path.unlink()
            files = [path for path in files if path not in excluded]
        # 回调异常或取消必须发生在发布前；成功重命名后不再调用外部代码。
        detail = "处理完成，准备发布结果。"
        if "filtered_lines" in counts:
            counts["duplicate_lines"] = counts["input_lines"] - counts["filtered_lines"] - counts["output_lines"] - counts.get("skipped_lines", 0)
            detail += f" 规则过滤 {counts['filtered_lines']} 行，重复移除 {counts['duplicate_lines']} 行。"
        if "duplicate_files" in counts:
            detail += (f" 跳过{counts['duplicate_files']}个完全相同文件；"
                       f"减少解析 {counts['skipped_input_bytes']} 字节；"
                       f"哈希读取 {counts['hashed_input_bytes']} 字节，"
                       f"逐块核对读取 {counts['verified_input_bytes']} 字节。")
        control.report("完成", counts["output_lines"], counts["output_lines"], detail, force=True)
        skipped = {row["path"] for row in control.skipped_sources}
        for group in groups:
            for item in group:
                if str(item[0]) in skipped:
                    continue
                control.check()
                with _source(item):
                    pass
        _plain_path(stage)
        if _signature(stage.stat())[:2] != stage_identity:
            raise ValueError("暂存目录身份变化；停止发布，请检查输出目录。")
        destination = parent / f"wordlist-{uuid.uuid4().hex}"
        if os.path.lexists(destination):
            raise FileExistsError(f"结果目录已存在：{destination}；请重试。")
        result = dict(output_dir=str(destination), files=[str(destination / p.name) for p in files],
                      **counts, removed_lines=counts["input_lines"] - counts["output_lines"],
                      elapsed_seconds=time.monotonic() - control.started, input_bytes=input_bytes)
        if control.skipped_sources:
            result["skipped_sources"] = control.skipped_sources
        if control.line_issues:
            result["line_issues"] = control.line_issues
        control.check()
        stage.rename(destination)
        return result
    finally:
        if os.path.lexists(stage):
            _plain_path(stage)
            if _signature(stage.stat())[:2] != stage_identity:
                raise ValueError("暂存目录身份变化；为保护其他文件，未清理替换后的目录。")
            shutil.rmtree(stage)
