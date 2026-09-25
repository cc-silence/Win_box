"""字典来源准备：只运行普通文本，文件夹递归枚举文本，不自动解压。"""

import gzip
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from uuid import uuid4
from .dictionary_availability import DictionarySourceUnavailable, source_call

TEXT_SUFFIXES = {".txt", ".lst", ".dic", ".wordlist"}
ARCHIVE_SUFFIXES = {".zip", ".7z", ".gz"}
HASH_CHUNK = 1024 * 1024
HASH_LIMIT = 1024 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 4096
MAX_BYTES = 256 * 1024 ** 3
MAX_RATIO = 1000
RESERVE = 256 * 1024 ** 2
MAX_METADATA = 4 * 1024 ** 2


class CompressedDictionaryUnsupported(ValueError):
    """压缩字典已禁用；与可跳过的磁盘读取故障及安全错误分别处理。"""


def require_text_dictionary(path):
    """文件入口统一拒绝压缩字典，避免旧配置或直接执行绕过界面限制。"""
    if path.suffix.lower() in ARCHIVE_SUFFIXES:
        raise CompressedDictionaryUnsupported(f"不再支持压缩字典：{path.name}。请先自行解压，再添加文本字典或解压后的文件夹。")
    if path.suffix.lower() not in TEXT_SUFFIXES:
        raise ValueError(f"不支持的字典格式：{path.name}，请选择 TXT/LST/DIC/WORDLIST 文本文件。")


def _check_zip_directory(source):
    """先读有界 EOCD/ZIP64 记录，避免 ZipFile 在数量校验前加载巨量目录。"""
    with source_call(source, source.open, "rb") as stream:
        size = source_call(source, source.stat).st_size
        source_call(source, stream.seek, max(0, size - 65557))
        tail = source_call(source, stream.read, 65557)
        position = tail.rfind(b"PK\x05\x06")
        if position < 0 or len(tail) - position < 22:
            raise ValueError("ZIP 目录结束记录无效。")
        record = struct.unpack("<4s4H2LH", tail[position:position + 22])
        _, disk, directory_disk, disk_count, count, directory_size, directory_offset, comment_size = record
        if disk or directory_disk or disk_count != count or position + 22 + comment_size != len(tail):
            raise ValueError("不支持分卷或目录结构异常的 ZIP。")
        absolute = size - len(tail) + position
        locator = b""
        if absolute >= 20:
            source_call(source, stream.seek, absolute - 20)
            locator = source_call(source, stream.read, 20)
        if locator.startswith(b"PK\x06\x07") or count == 65535 or directory_size == 0xffffffff or directory_offset == 0xffffffff:
            if absolute < 20:
                raise ValueError("ZIP64 目录定位记录缺失。")
            signature, disk, offset, disks = struct.unpack("<4sLQL", locator)
            if signature != b"PK\x06\x07" or disk or disks != 1 or offset > absolute - 76:
                raise ValueError("ZIP64 目录定位记录无效。")
            source_call(source, stream.seek, offset)
            raw = source_call(source, stream.read, 56)
            if len(raw) != 56:
                raise ValueError("ZIP64 目录记录截断。")
            values = struct.unpack("<4sQ2H2L4Q", raw)
            if values[0] != b"PK\x06\x06" or values[4] or values[5] or values[6] != values[7]:
                raise ValueError("不支持分卷 ZIP64。")
            count, directory_size = values[7], values[8]
        if count > MAX_ARCHIVE_ENTRIES or directory_size > MAX_METADATA:
            raise ValueError("ZIP 目录条目或元数据超过安全上限。")


def safe_member(name):
    """拒绝 Windows 路径穿越、设备名、ADS 和路径别名。"""
    normalized = name.replace("\\", "/")
    if any(part in {".", ".."} for part in normalized.split("/")):
        raise ValueError(f"压缩包成员路径不安全：{name!r}")
    parts = PurePosixPath(normalized).parts
    if not parts or normalized.startswith("/") or len(normalized) > 500:
        raise ValueError(f"压缩包成员路径无效：{name!r}")
    for part in parts:
        if part in {".", ".."} or part.endswith((".", " ")) or re.search(r'[<>:"|?*\x00-\x1f]', part):
            raise ValueError(f"压缩包成员路径不安全：{name!r}")
        if re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part):
            raise ValueError(f"压缩包包含保留设备名：{name!r}")
    return "/".join(parts)


def resolve_dictionary_sources(sources, cancel, *, allow_empty=False, unavailable=None):
    """按来源报告普通 I/O 失败，保留有效同级来源；格式和安全错误仍抛出。"""
    paths = []
    for source in sources:
        try:
            paths.extend(_resolve_dictionary_source((source,), cancel, allow_empty=True, unavailable=unavailable))
        except InterruptedError:
            raise
        except CompressedDictionaryUnsupported as exc:
            if unavailable is None:
                raise
            from modules.config_services.capture_settings_manager import CaptureSettingsManager
            name = source["path"] if isinstance(source, dict) else source
            unavailable(DictionarySourceUnavailable(CaptureSettingsManager.resolve_path(name), exc))
        except OSError as exc:
            if unavailable is None:
                raise
            from modules.config_services.capture_settings_manager import CaptureSettingsManager
            name = source["path"] if isinstance(source, dict) else source
            unavailable(DictionarySourceUnavailable(CaptureSettingsManager.resolve_path(name), exc))
    if not paths and not allow_empty:
        raise ValueError("所选来源中没有可用字典，请检查路径、权限及启用状态。")
    return tuple(dict.fromkeys(paths))


def _resolve_dictionary_source(sources, cancel, *, allow_empty=False, unavailable=None):
    """只枚举并校验来源路径，冻结文件夹顺序，不读取或解压字典内容。"""
    paths = []
    seen = set()
    from modules.config_services.capture_settings_manager import CaptureSettingsManager
    started = time.monotonic()

    def check():
        if cancel.is_set():
            raise InterruptedError("字典准备已取消。")
        if time.monotonic() - started > 120:
            raise TimeoutError("字典来源枚举超过两分钟，请检查目录和存储设备。")

    for source in sources:
        check()
        record = source if isinstance(source, dict) else {"path": source}
        if not CaptureSettingsManager._bool(record.get("enabled"), True):
            continue
        path = CaptureSettingsManager.resolve_path(record["path"])
        if path.suffix.lower() in ARCHIVE_SUFFIXES and not path.is_dir():
            require_text_dictionary(path)
        path = path.resolve(strict=True)
        excluded = {os.path.normcase(str(CaptureSettingsManager.resolve_path(item).resolve()))
                    for item in record.get("excluded_paths", ())}
        if path.is_dir():
            found = []
            pending = [path]
            while pending:
                directory = pending.pop()
                try:
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            check()
                            candidate = Path(entry.path)
                            if os.path.normcase(str(candidate)) in excluded:
                                continue
                            try:
                                metadata = entry.stat(follow_symlinks=False)
                            except OSError as exc:
                                if unavailable is None:
                                    raise
                                unavailable(DictionarySourceUnavailable(candidate, exc))
                                continue
                            if entry.is_symlink() or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                                continue
                            if stat.S_ISDIR(metadata.st_mode):
                                pending.append(candidate)
                            elif candidate.suffix.lower() in TEXT_SUFFIXES:
                                found.append(candidate)
                except InterruptedError:
                    raise
                except OSError as exc:
                    if unavailable is None:
                        raise
                    unavailable(DictionarySourceUnavailable(directory, exc))
            candidates = sorted(found, key=lambda item: (item.relative_to(path).as_posix().casefold(), str(item)))
        else:
            candidates = [path]
        for candidate in candidates:
            check()
            identity = os.path.normcase(str(candidate.resolve()))
            if identity in excluded:
                continue
            try:
                metadata = candidate.stat()
            except OSError as exc:
                if unavailable is None:
                    raise
                unavailable(DictionarySourceUnavailable(candidate, exc))
                continue
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError(f"字典不是普通文件：{candidate}，请选择有效文本文件。")
            require_text_dictionary(candidate)
            identity = os.path.normcase(str(candidate.resolve()))
            if identity not in seen:
                paths.append(str(candidate))
                seen.add(identity)
    if not paths and not allow_empty:
        raise ValueError("所选来源中没有可用字典，请选择 TXT/LST/DIC/WORDLIST 文件。")
    return tuple(paths)


def iter_dictionary_jobs(sources, cache_root, cancel, progress, unavailable=None):
    """逐个返回文本路径及稳定身份；旧压缩来源拒绝执行，不创建解压缓存。"""
    if any(isinstance(source, dict) for source in sources):
        sources = resolve_dictionary_sources(sources, cancel, allow_empty=True, unavailable=unavailable)
    seen = set()
    for index, source in enumerate(sources, 1):
        if cancel.is_set():
            raise InterruptedError("字典准备已取消。")
        path = Path(source)
        label = f"字典来源 {index}/{len(sources)}（{path.name}）"

        try:
            require_text_dictionary(path)
            metadata = source_call(path, path.stat)
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError(f"字典不是普通文件：{path}，请选择有效文本文件。")
        except CompressedDictionaryUnsupported as exc:
            if unavailable is None:
                raise
            unavailable(DictionarySourceUnavailable(path, exc))
            continue
        except DictionarySourceUnavailable as exc:
            if unavailable is None:
                raise
            unavailable(exc)
            continue
        identity = os.path.normcase(str(path.resolve()))
        if identity in seen:
            continue
        seen.add(identity)
        yield str(path), index, label, (identity, "")


def prepare_dictionaries(sources, cache_root, cancel, progress):
    """返回文本来源列表；保留调用签名，不再创建字典解压缓存。"""
    sources = resolve_dictionary_sources(sources, cancel)
    return tuple(path for path, _, _, _ in iter_dictionary_jobs(sources, cache_root, cancel, progress))


def opposite_dictionary_case_labels(first, second):
    """仅按文件名明确的大写/小写标记排除疑似项；未知或混合标记不推断内容。"""
    labels = []
    for path in (first, second):
        name = Path(path).stem.casefold()
        upper = "大写" in name or "uppercase" in name
        lower = "小写" in name or "lowercase" in name
        labels.append(1 if upper and not lower else -1 if lower and not upper else 0)
    return labels[0] * labels[1] == -1


def file_content_hash(path, cancel):
    """按块计算 blake2b-128 内容哈希；调用方已按大小分组，仅对小文件调用。

    参数 path 是已解析的本地文件；cancel 响应取消。返回值是十六进制摘要。
    副作用：只读文件，不修改。调用限制：大文件由调用方跳过，避免长时间占用导入。
    """
    digest = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as stream:
        while True:
            if cancel.is_set():
                raise InterruptedError("字典导入已取消。")
            block = stream.read(HASH_CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def prepare_dictionary_import(existing, selected, cancel, *, verify_content=True, progress=None):
    """后台冻结导入元数据；同路径去重，大小初筛后小文件按内容哈希确认。

    返回来源、候选、疑似（需手动）、已确认重复及重复报告，不修改原文件。
    大于 500MB 的同大小文件跳过哈希，保留手动确认，避免长时间占用导入。
    existing 包括未启用的来源，其排除记录仍然生效。
    """
    from modules.config_services.capture_settings_manager import CaptureSettingsManager

    started = time.monotonic()

    class Deadline:
        def is_set(self):
            if time.monotonic() - started > 120:
                raise TimeoutError("字典导入枚举超过两分钟，请检查来源目录后重试。")
            return cancel.is_set()

    bounded_cancel = Deadline()
    seen = set()
    sizes = {}

    def remember(path):
        if bounded_cancel.is_set():
            raise InterruptedError("字典导入已取消。")
        identity = os.path.normcase(str(Path(path).resolve()))
        size = Path(path).stat().st_size
        key = (Path(path).suffix.lower() in ARCHIVE_SUFFIXES, size)
        matches = tuple(other for other in sizes.get(key, ())
                        if not opposite_dictionary_case_labels(path, other))
        if identity not in seen:
            seen.add(identity)
            sizes.setdefault(key, []).append(path)
        return identity, size, matches

    roots = {}
    for source in existing:
        record = dict(source, enabled=True)
        roots[os.path.normcase(str(CaptureSettingsManager.resolve_path(record["path"]).resolve()))] = record
        try:
            existing_paths = resolve_dictionary_sources([record], bounded_cancel, allow_empty=True)
        except CompressedDictionaryUnsupported:
            continue
        except OSError:
            continue
        for path in existing_paths:
            remember(path)
    sources, candidates, suspects, skipped_paths = [], [], [], []
    selected_roots = set()
    for selected_path in selected:
        if bounded_cancel.is_set():
            raise InterruptedError("字典导入已取消。")
        root = CaptureSettingsManager.resolve_path(selected_path).resolve(strict=True)
        identity = os.path.normcase(str(root))
        folder = root.is_dir()
        if not folder:
            require_text_dictionary(root)
        repeated_folder = identity in roots and folder
        if identity in selected_roots or (identity in roots and not folder):
            skipped_paths.append({"path": str(root),
                                  "existing": str(root) if identity in roots else str(selected_path)})
            continue
        selected_roots.add(identity)
        files = resolve_dictionary_sources([str(root)], bounded_cancel, allow_empty=folder)
        source_index = len(sources)
        prior_exclusions = [str(CaptureSettingsManager.resolve_path(item).resolve())
                            for item in roots.get(identity, {}).get("excluded_paths", ())]
        source = {"path": str(root), "enabled": True, "excluded_paths": prior_exclusions, "folder": folder,
                  "size": None if folder else root.stat().st_size}
        sources.append(source)
        for path in files:
            identity = os.path.normcase(str(Path(path).resolve()))
            if identity in seen:
                if not repeated_folder:
                    source["excluded_paths"].append(path)
                continue
            _, size, matches = remember(path)
            candidate = {"path": path, "size": size, "matches": matches, "source": source_index}
            candidates.append(candidate)
            if matches:
                suspects.append(candidate)
    confirmed = []
    if verify_content and suspects:
        hashes = {}
        total = len(suspects)
        for number, candidate in enumerate(list(suspects), 1):
            if bounded_cancel.is_set():
                raise InterruptedError("字典导入已取消。")
            if progress is not None:
                try:
                    progress(number, total, candidate["path"])
                except Exception:
                    pass
            if candidate["size"] > HASH_LIMIT:
                candidate["hash_skipped"] = "large"
                continue
            try:
                targets = [candidate["path"], *[p for p in candidate["matches"] if Path(p).stat().st_size <= HASH_LIMIT]]
            except OSError:
                continue
            if len(targets) < 2:
                candidate["hash_skipped"] = "large"
                continue
            try:
                for item in targets:
                    if item not in hashes:
                        hashes[item] = file_content_hash(Path(item), bounded_cancel)
            except (OSError, InterruptedError):
                if bounded_cancel.is_set():
                    raise
                for item in targets:
                    hashes.pop(item, None)
                candidate["hash_skipped"] = "unreadable"
                continue
            same = [p for p in candidate["matches"] if hashes.get(p) == hashes[candidate["path"]]]
            same = [p for p in same if os.path.normcase(p) != os.path.normcase(candidate["path"])]
            if same:
                candidate["confirmed"] = True
                candidate["duplicate_of"] = same[0]
                confirmed.append({"path": candidate["path"], "duplicate_of": same[0],
                                  "size": candidate["size"], "source": candidate["source"]})
                suspects.remove(candidate)
            elif all(os.path.normcase(p) == os.path.normcase(candidate["path"]) for p in candidate["matches"]):
                # 同一文件归入不同预设属于有意共享，留给用户手动确认。
                continue
            else:
                # 内容不同则不是重复，直接保留，不再打扰用户。
                candidate["matches"] = ()
                suspects.remove(candidate)
    return {"sources": sources, "candidates": candidates, "suspects": suspects,
            "confirmed": confirmed, "skipped_paths": skipped_paths}


def commit_dictionary_import(plan, accepted):
    """按用户选中的疑似项构造新增来源；内容确认重复自动跳过，干净项保留。"""
    accepted = set(accepted)
    confirmed_paths = {item["path"] for item in plan.get("confirmed", ())}
    sources = [dict(source, excluded_paths=list(source["excluded_paths"])) for source in plan["sources"]]
    included = set()
    for candidate in plan["candidates"]:
        source = sources[candidate["source"]]
        if candidate["path"] in accepted:
            source["excluded_paths"] = [path for path in source["excluded_paths"]
                if os.path.normcase(path) != os.path.normcase(candidate["path"])]
            included.add(candidate["source"])
        elif candidate["path"] in confirmed_paths:
            source["excluded_paths"].append(candidate["path"])
        elif candidate.get("matches"):
            source["excluded_paths"].append(candidate["path"])
        else:
            source["excluded_paths"] = [path for path in source["excluded_paths"]
                if os.path.normcase(path) != os.path.normcase(candidate["path"])]
            included.add(candidate["source"])
    for source in sources:
        source["excluded_paths"] = list(dict.fromkeys(source["excluded_paths"]))
    # 保留文件夹引用和排除记忆，即使这次全部文件都被跳过。
    return [source for index, source in enumerate(sources) if source["folder"] or index in included]


def duplicate_report(plan, accepted):
    """返回本次导入的重复清单；每项含新路径、重复对象、大小及是否自动确认。"""
    accepted = set(accepted)
    report = []
    for item in plan.get("confirmed", ()):
        if item["path"] in accepted:
            continue
        report.append({"path": item["path"], "duplicate_of": item["duplicate_of"],
                       "size": item["size"], "automatic": True})
    for candidate in plan.get("suspects", ()):
        if candidate.get("matches") and candidate["path"] not in accepted:
            first = candidate["matches"][0]
            report.append({"path": candidate["path"], "duplicate_of": first,
                           "size": candidate["size"],
                           "automatic": False,
                           "manual": bool(candidate.get("hash_skipped"))})
    return report


def _extract(source, cache_root, cancel, progress):
    """预检压缩元数据，事务式提取；缓存身份和恢复输入使用同一文件版本。"""
    stamp = source_call(source, source.stat)
    with source_call(source, source.open, "rb") as stream:
        signature = source_call(source, stream.read, 6)
    expected = {".zip": b"PK", ".7z": b"7z\xbc\xaf\x27\x1c", ".gz": b"\x1f\x8b\x08"}[source.suffix.lower()]
    if not signature.startswith(expected):
        raise ValueError(f"压缩包内容与扩展名不符：{source.name}，仅支持 ZIP/7Z/GZ。")
    identity = [str(source), stamp.st_size, stamp.st_mtime_ns]
    key = hashlib.sha256(repr(identity).encode("utf-8")).hexdigest()
    destination = cache_root / key
    if destination.exists() and (destination.is_symlink() or
            getattr(destination.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"字典缓存目录不能是链接：{destination}，请检查缓存目录。")
    manifest = destination / "manifest.json"
    if manifest.is_file():
        if manifest.stat().st_size > MAX_METADATA:
            raise ValueError(f"字典缓存元数据过大：{manifest}，请检查缓存目录。")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data.get("source") == identity:
            records = data.get("files", [])
            if records and len(records) <= MAX_ARCHIVE_ENTRIES and all((destination / safe_member(item[0])).resolve().is_relative_to(destination.resolve())
                               and (destination / item[0]).is_file()
                               and not (destination / item[0]).is_symlink()
                               and (destination / item[0]).stat().st_size == item[1]
                               and (destination / item[0]).stat().st_mtime_ns == item[2] for item in records):
                for item in records:
                    member = destination / item[0]
                    for part in (member, *member.parents):
                        if part == destination:
                            break
                        if part.is_symlink() or getattr(part.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            raise ValueError(f"字典缓存包含链接：{member}，请检查缓存目录。")
                return [destination / item[0] for item in records]
        raise ValueError(f"字典缓存内容已变更：{destination}，请移开该缓存目录后重新准备。")
    cache_root.mkdir(parents=True, exist_ok=True)
    budget = min(MAX_BYTES, stamp.st_size * MAX_RATIO, max(0, shutil.disk_usage(cache_root).free - RESERVE))
    if budget <= 0:
        raise OSError(f"字典缓存空间不足：{cache_root}，请释放磁盘空间。")
    temporary = cache_root / f".prepare-{uuid4().hex}"
    temporary.mkdir()
    started = time.monotonic()
    emitted = 0.0
    written = 0
    progress_total = 0

    def check():
        if cancel.is_set():
            raise InterruptedError("字典准备已取消。")
        if time.monotonic() - started > 3600:
            raise TimeoutError("字典提取超过一小时，请检查压缩包及存储设备。")

    def report(count, force=False):
        nonlocal emitted
        check()
        now = time.monotonic()
        if force or now - emitted >= 0.5:
            emitted = now
            progress({"title": f"准备字典：{source.name}", "detail": f"已提取 {count} 字节。",
                      "phase_id": key + ":extract", "counter_unit": "bytes",
                      "current": count, "total": progress_total, "indeterminate": progress_total <= 0})

    def copy(stream, target):
        nonlocal written
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            while True:
                check()
                chunk = source_call(source, stream.read, 1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > budget:
                    raise ValueError("字典提取超过空间或解压倍率上限，已停止；请检查压缩包。")
                output.write(chunk)
                report(written)

    try:
        report(0)
        suffix = source.suffix.lower()
        if suffix == ".zip":
            _check_zip_directory(source)
            with source_call(source, source.open, "rb") as raw_source, zipfile.ZipFile(raw_source) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_ARCHIVE_ENTRIES:
                    raise ValueError("压缩包条目过多。")
                names = set()
                total = 0
                selected = []
                for entry in entries:
                    check()
                    name = safe_member(entry.filename)
                    if name.casefold() in names or name.casefold() == "manifest.json":
                        raise ValueError("压缩包包含重名或保留路径。")
                    names.add(name.casefold())
                    if entry.flag_bits & 1 or stat.S_ISLNK(entry.external_attr >> 16):
                        raise ValueError("不支持加密或包含符号链接的字典压缩包。")
                    total += entry.file_size
                    if total > budget or entry.file_size > max(1, entry.compress_size) * MAX_RATIO:
                        raise ValueError("压缩包声明体积超过空间或解压倍率上限。")
                    if not entry.is_dir() and Path(name).suffix.lower() in TEXT_SUFFIXES:
                        selected.append((name, entry))
                progress_total = sum(entry.file_size for _, entry in selected)
                report(0, force=True)
                for name, entry in sorted(selected):
                    with archive.open(entry) as stream:
                        copy(stream, temporary / name)
        elif suffix == ".gz":
            name = safe_member(source.stem)
            if Path(name).suffix.lower() not in TEXT_SUFFIXES:
                name += ".txt"
            # Gzip ISIZE 仅为模 2^32 的末成员长度，不能当作完整体积预检。
            # 使用压缩体积倍率与可用空间预算，流式输出每块强制核对实际体积。
            with source_call(source, source.open, "rb") as raw_source, gzip.GzipFile(fileobj=raw_source) as stream:
                copy(stream, temporary / name)
        else:
            from modules.platform_services.windows_archive_tools import resolve_7zip_executable
            from modules.platform_services.process_capture import capture_process
            exe = resolve_7zip_executable()
            if not exe:
                raise ValueError("缺少 7-Zip，无法准备 7Z 字典；请检查 WinBox 内置工具。")
            listing_result = capture_process([exe, "l", "-slt", "-ba", "-sccUTF-8", "-p", "--", source], cancel)
            if listing_result.returncode:
                raise ValueError(f"7Z 目录读取失败（{listing_result.returncode}），请检查格式、加密或文件损坏。")
            listing = listing_result.stdout.decode("utf-8", errors="strict")
            records = []
            for block in listing.replace("\r", "").split("\n\n"):
                record = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
                if record:
                    records.append(record)
            if not records or len(records) > MAX_ARCHIVE_ENTRIES:
                raise ValueError("7Z 压缩包目录无效或条目过多。")
            names = set()
            total = 0
            for record in records:
                check()
                name = safe_member(record.get("Path", ""))
                if name.casefold() in names or name.casefold() == "manifest.json":
                    raise ValueError("7Z 压缩包包含重名或保留路径。")
                names.add(name.casefold())
                if record.get("Encrypted") == "+" or any("link" in key.lower() for key in record):
                    raise ValueError("不支持加密或包含链接的 7Z 字典。")
                total += int(record.get("Size", 0))
                if total > budget:
                    raise ValueError("7Z 声明体积超过空间或解压倍率上限。")
            selected_records = [record for record in records if Path(record["Path"]).suffix.lower() in TEXT_SUFFIXES]
            if all("Size" in record for record in selected_records):
                progress_total = sum(int(record["Size"]) for record in selected_records)
            report(0, force=True)

            def check_extraction():
                check()
                size = sum(path.stat().st_size for path in temporary.rglob("*") if path.is_file())
                if size > budget:
                    raise ValueError("7Z 提取超过空间预算，已停止。")
                report(size)

            includes = [f"-ir!*{suffix}" for suffix in sorted(TEXT_SUFFIXES)]
            extracted = capture_process([exe, "x", "-y", "-p", "-sccUTF-8", "-bso0", "-bsp0", f"-o{temporary}", *includes, "--", source],
                                        cancel, check_extraction, timeout=3600)
            if extracted.returncode:
                raise ValueError(f"7Z 提取失败（{extracted.returncode}），请检查加密、文件损坏或目录权限。")
        check()
        if source_call(source, source.stat).st_size != stamp.st_size or source_call(source, source.stat).st_mtime_ns != stamp.st_mtime_ns:
            raise ValueError("压缩包在准备期间发生变化，请重新开始。")
        files = sorted((path for path in temporary.rglob("*") if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES),
                       key=lambda path: (path.relative_to(temporary).as_posix().casefold(), str(path)))
        if not files or any(path.is_symlink() for path in temporary.rglob("*")):
            raise ValueError("压缩包没有可用文本字典或包含链接。")
        records = [[path.relative_to(temporary).as_posix(), path.stat().st_size, path.stat().st_mtime_ns] for path in files]
        report(sum(item[1] for item in records), force=True)
        (temporary / "manifest.json").write_text(json.dumps({"source": identity, "files": records}), encoding="utf-8")
        temporary.rename(destination)
        return [destination / item[0] for item in records]
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
