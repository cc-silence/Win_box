"""字典来源准备：普通文本直接引用，压缩包一次提取到稳定缓存。"""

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
from pathlib import Path, PurePosixPath
from uuid import uuid4

TEXT_SUFFIXES = {".txt", ".lst", ".dic", ".wordlist"}
ARCHIVE_SUFFIXES = {".zip", ".7z", ".gz"}
MAX_ENTRIES = 4096
MAX_BYTES = 256 * 1024 ** 3
MAX_RATIO = 1000
RESERVE = 256 * 1024 ** 2
MAX_METADATA = 4 * 1024 ** 2


def _check_zip_directory(source):
    """先读有界 EOCD/ZIP64 记录，避免 ZipFile 在数量校验前加载巨量目录。"""
    with source.open("rb") as stream:
        size = source.stat().st_size
        stream.seek(max(0, size - 65557))
        tail = stream.read(65557)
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
            stream.seek(absolute - 20)
            locator = stream.read(20)
        if locator.startswith(b"PK\x06\x07") or count == 65535 or directory_size == 0xffffffff or directory_offset == 0xffffffff:
            if absolute < 20:
                raise ValueError("ZIP64 目录定位记录缺失。")
            signature, disk, offset, disks = struct.unpack("<4sLQL", locator)
            if signature != b"PK\x06\x07" or disk or disks != 1 or offset > absolute - 76:
                raise ValueError("ZIP64 目录定位记录无效。")
            stream.seek(offset)
            raw = stream.read(56)
            if len(raw) != 56:
                raise ValueError("ZIP64 目录记录截断。")
            values = struct.unpack("<4sQ2H2L4Q", raw)
            if values[0] != b"PK\x06\x06" or values[4] or values[5] or values[6] != values[7]:
                raise ValueError("不支持分卷 ZIP64。")
            count, directory_size = values[7], values[8]
        if count > MAX_ENTRIES or directory_size > MAX_METADATA:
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


def resolve_dictionary_sources(sources, cancel):
    """只枚举并校验来源路径，冻结文件夹顺序，不读取或解压字典内容。"""
    paths = []
    seen = set()
    for source in sources:
        if cancel.is_set():
            raise InterruptedError("字典准备已取消。")
        path = Path(source).resolve(strict=True)
        if path.is_dir():
            found = []
            count = 0
            pending = [path]
            while pending:
                with os.scandir(pending.pop()) as entries:
                    for entry in entries:
                        if cancel.is_set():
                            raise InterruptedError("字典准备已取消。")
                        count += 1
                        if count > MAX_ENTRIES:
                            raise ValueError(f"字典文件夹条目超过 {MAX_ENTRIES}：{path}")
                        metadata = entry.stat(follow_symlinks=False)
                        if entry.is_symlink() or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            continue
                        candidate = Path(entry.path)
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(candidate)
                        elif candidate.suffix.lower() in TEXT_SUFFIXES | ARCHIVE_SUFFIXES:
                            found.append(candidate)
            candidates = sorted(found, key=lambda item: (item.relative_to(path).as_posix().casefold(), str(item)))
        else:
            candidates = [path]
        for candidate in candidates:
            if cancel.is_set():
                raise InterruptedError("字典准备已取消。")
            if not candidate.is_file():
                raise ValueError(f"字典不是普通文件：{candidate}，请选择有效文本或压缩包。")
            if candidate.suffix.lower() not in TEXT_SUFFIXES | ARCHIVE_SUFFIXES:
                raise ValueError(f"不支持的字典格式：{candidate.name}，请选择文本或 ZIP/7Z/GZ。")
            identity = os.path.normcase(str(candidate.resolve()))
            if identity not in seen:
                paths.append(str(candidate))
                seen.add(identity)
            if len(paths) > MAX_ENTRIES:
                raise ValueError("字典文件总数超过安全上限。")
    if not paths:
        raise ValueError("所选来源中没有可用字典，请选择 TXT/LST/DIC/WORDLIST 文件。")
    return tuple(paths)


def iter_dictionary_jobs(sources, cache_root, cancel, progress):
    """到达来源才准备缓存；逐项返回路径、来源序号和成员说明，可供多个目标重放。"""
    seen = set()
    for index, source in enumerate(sources, 1):
        if cancel.is_set():
            raise InterruptedError("字典准备已取消。")
        path = Path(source)
        if not path.is_file():
            raise ValueError(f"字典不是普通文件：{path}，请选择有效文本或压缩包。")
        label = f"字典来源 {index}/{len(sources)}（{path.name}）"

        def report(payload):
            progress(dict(payload, job_text=label, job_index=index, job_total=len(sources)))

        expanded = (_extract(path, Path(cache_root), cancel, report)
                    if path.suffix.lower() in ARCHIVE_SUFFIXES else [path])
        for member, item in enumerate(expanded, 1):
            if cancel.is_set():
                raise InterruptedError("字典准备已取消。")
            identity = os.path.normcase(str(item.resolve()))
            if identity in seen:
                continue
            seen.add(identity)
            if len(seen) > MAX_ENTRIES:
                raise ValueError("字典文件总数超过安全上限。")
            detail = f"；成员 {member}/{len(expanded)}（{item.name}）" if path.suffix.lower() in ARCHIVE_SUFFIXES else ""
            yield str(item), index, label + detail


def prepare_dictionaries(sources, cache_root, cancel, progress):
    """为需要完整路径列表的调用方准备全部来源，沿用同一缓存与安全检查。"""
    sources = resolve_dictionary_sources(sources, cancel)
    return tuple(path for path, _, _ in iter_dictionary_jobs(sources, cache_root, cancel, progress))


def _extract(source, cache_root, cancel, progress):
    """预检压缩元数据，事务式提取；缓存身份和恢复输入使用同一文件版本。"""
    stamp = source.stat()
    with source.open("rb") as stream:
        signature = stream.read(6)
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
            if records and len(records) <= MAX_ENTRIES and all((destination / safe_member(item[0])).resolve().is_relative_to(destination.resolve())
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
                chunk = stream.read(1024 * 1024)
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
            with zipfile.ZipFile(source) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_ENTRIES:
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
            with gzip.open(source, "rb") as stream:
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
            if not records or len(records) > MAX_ENTRIES:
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
        if source.stat().st_size != stamp.st_size or source.stat().st_mtime_ns != stamp.st_mtime_ns:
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
