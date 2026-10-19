"""错误日志导出：后台限量读取、再脱敏和原子发布。"""
import json
import os
from pathlib import Path
import tempfile
import time
import zipfile

from modules.error_logs import MAX_FILE_BYTES, MAX_TOTAL_BYTES, RETENTION_DAYS, redact_error, regular_file


def export_error_logs(destination, store=None, cancel=None, timeout=60):
    """将最近七天错误导出为 ZIP；取消或失败不覆盖目标。"""
    deadline = time.monotonic() + timeout

    def check():
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Export cancelled")
        if time.monotonic() >= deadline:
            raise TimeoutError("Error log export timed out")

    check()
    if store is None:
        from modules.error_log_hooks import current_error_logs
        store = current_error_logs()
    destination = Path(destination).absolute()
    store.validate_directory()
    if destination.parent.resolve() == store.directory.resolve():
        raise ValueError("请将导出包保存到错误日志目录以外，例如桌面或下载目录。")
    with store.lock:
        store.cleanup()
        files = [(path, info) for path, info in store.files()
                 if info.st_size and info.st_mtime >= store.clock() - RETENTION_DAYS * 86400]
    if not files:
        detail = ("\n记录服务提示：" + redact_error(store.last_error)) if store.last_error else ""
        raise ValueError("最近 7 天没有可导出的错误日志。" + detail)
    fd, temporary = tempfile.mkstemp(prefix=".winbox-errors-", suffix=".part", dir=destination.parent)
    os.close(fd)
    included, skipped, used = [], [], 0
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for path, _ in files:
                check()
                try:
                    # 每文件最多 1 MiB，不在整个压缩过程占用写入锁。
                    with store.lock:
                        before = regular_file(path)
                        if before is None:
                            raise ValueError("Not a regular error log")
                        with path.open("rb") as stream:
                            opened = os.fstat(stream.fileno())
                            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                                raise ValueError("Error log identity changed")
                            chunks, size = [], 0
                            while size < MAX_FILE_BYTES:
                                check()
                                chunk = stream.read(min(65536, MAX_FILE_BYTES - size))
                                if not chunk:
                                    break
                                chunks.append(chunk)
                                size += len(chunk)
                    text = redact_error(b"".join(chunks).decode("utf-8", errors="replace"))
                    if before.st_size > MAX_FILE_BYTES:
                        text += "\n[truncated at 1 MiB]"
                    data = text.encode("utf-8")
                    if used + len(data) > MAX_TOTAL_BYTES:
                        skipped.append({"file": path.name, "reason": "Export size budget exceeded"})
                        continue
                    archive.writestr("errors/" + path.name, data)
                    used += len(data)
                    included.append(path.name)
                except (OSError, ValueError) as exc:
                    if isinstance(exc, (InterruptedError, TimeoutError)):
                        raise
                    skipped.append({"file": path.name, "reason": redact_error(str(exc))})
            if not included:
                raise OSError("错误日志读取失败，请确认日志文件可读后重试。")
            archive.writestr("manifest.json", json.dumps({
                "app_version": store.version, "retention_days": RETENTION_DAYS,
                "included": included, "skipped": skipped,
                "recording_error": redact_error(store.last_error),
                "note": "Errors only. Native crash stacks contain no local variable values.",
            }, ensure_ascii=True, indent=2))
        check()
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return {"zip_path": str(destination), "diagnostics_included": len(included),
            "info_lines": 0, "skipped": skipped}
