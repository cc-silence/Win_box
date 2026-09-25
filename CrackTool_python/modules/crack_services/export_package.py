"""按目标归一化内容预检和导出；不读取共享原始包进行格式猜测。"""

import os
import struct
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot

from modules.capture_services.openwrt.result_converter import safe_result_stem, unique_result_path
from .background_job import CrackBackgroundJob
from .hash_records import _parse_22000_line
from .models import CrackProgress

_FORMAT_LABELS = {
    "22000": "Hashcat 22000（通用，推荐）",
    "hccapx": "Hashcat HCCAPX（旧版兼容）",
    "source": "原始文件（导入时的原样）",
}
_MAX_BYTES = 8 * 1024 * 1024
_MAX_SOURCE_BYTES = 64 * 1024 * 1024


def _hccapx_record(line):
    """严格转换 M2 消息对，保留原始 SSID 字节，不推测标志位。"""
    _parse_22000_line(line, 1, True)
    fields = line.split("*")
    if fields[1] == "01":
        raise ValueError("WPA*01 / PMKID 没有 HCCAPX 必需的 MIC、nonce 和 EAPOL。")
    pair = int(fields[8], 16)
    if pair not in (0, 2):
        raise ValueError(f"消息对 {pair:02x} 或其标志不支持；仅支持严格 M2 消息对 00/02。")
    ssid, mic, ap, sta, nonce, eapol = (bytes.fromhex(fields[i]) for i in (5, 2, 3, 4, 6, 7))
    info = int.from_bytes(eapol[5:7], "big")
    keyver = info & 7
    if (keyver not in (1, 2, 3) or info != (0x108 | keyver)
            or eapol[4] not in (2, 254)
            or not any(mic) or not any(nonce) or not any(eapol[17:49])
            or 99 + int.from_bytes(eapol[97:99], "big") != len(eapol)):
        raise ValueError("M2 密钥版本、标志、MIC、nonce 或 Key Data 长度无效。")
    return struct.pack("<4sIBB32sB16s6s32s6s32sH256s", b"HCPX", 4, pair,
                       len(ssid), ssid, keyver, mic, ap, nonce, sta,
                       eapol[17:49], len(eapol), eapol)


def _records(target, check=lambda: None):
    """有界读取目标工作副本，逐行返回规范记录或明确拒收原因。"""
    path = Path(str(target.hash_file or ""))
    if not target.hash_file or not path.is_file():
        raise ValueError("归一化文件缺失，请重新导入。")
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError("归一化文件超过 8 MiB 校验上限，请按网络拆分后重新导入。")
    total = 0
    identity = None
    with path.open("rb") as handle:
        before = os.fstat(handle.fileno())
        number = 0
        while True:
            check()
            raw = handle.readline(2049)
            if not raw:
                break
            number += 1
            total += len(raw)
            if total > _MAX_BYTES or len(raw) > 2048 or number > 20000:
                raise ValueError("归一化文件或记录超过校验上限。")
            if not raw.strip():
                continue
            try:
                line, _name, ap = _parse_22000_line(raw.decode("ascii").strip(), number, True)
                fields = line.split("*")
                current = (fields[5].lower(), ap)
                if target.bssid and ap != str(target.bssid).upper():
                    raise ValueError("记录不属于所选目标 BSSID。")
                if identity is not None and current != identity:
                    raise ValueError("工作副本包含其他网络，请重新按网络导入。")
                identity = current
            except ValueError as exc:
                yield None, f"第 {number} 条：{exc}"
            else:
                yield line, ""
        after = os.fstat(handle.fileno())
        current = path.stat()
        if any((item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns) !=
               (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) for item in (after, current)):
            raise ValueError("目标工作副本在读取期间发生变化，请重新预检后导出。")


def _qualify(target, fmt, output=None, check=lambda: None):
    """预检和写临时文件共用入口，返回有效数、拒收数及首个原因。"""
    valid = rejected = 0
    reason = ""
    for line, error in _records(target, check):
        if not error:
            try:
                data = _hccapx_record(line) if fmt == "hccapx" else (line + "\n").encode("ascii")
            except ValueError as exc:
                error = str(exc)
        if error:
            rejected += 1
            reason = reason or error
        else:
            valid += 1
            if output is not None:
                output.write(data)
    return valid, rejected, reason or ("文件没有有效记录。" if not valid else "")


def available_formats(target, allow_partial=False, check=lambda: None):
    """返回原有四元组列表；原因含记录计数。应由后台预计算。"""
    rows = []
    for fmt in ("22000", "hccapx"):
        try:
            valid, rejected, reason = _qualify(target, fmt, check=check)
            enabled = valid > 0 and (not rejected or allow_partial)
            detail = f"可导出 {valid} 条，不能导出 {rejected} 条。"
            if rejected or not valid:
                detail += reason
            if valid and rejected:
                detail += " 部分转换需要显式勾选。"
        except (InterruptedError, TimeoutError):
            raise
        except (OSError, ValueError) as exc:
            enabled, detail = False, str(exc)
        rows.append((fmt, _FORMAT_LABELS[fmt], enabled, detail))
    check()
    try:
        source_ok = bool(target.source) and Path(target.source).is_file()
        detail = "原样复制，可能包含同一来源中的其他网络。" if source_ok else "原始文件缺失或已被移动。"
        if source_ok and Path(target.source).stat().st_size > _MAX_SOURCE_BYTES:
            source_ok, detail = False, "原始文件超过 64 MiB 导出上限，请拆分后导出。"
    except OSError as exc:
        source_ok, detail = False, f"无法读取原始文件：{exc}"
    rows.append(("source", _FORMAT_LABELS["source"], source_ok, detail))
    return tuple(rows)


def export_targets(targets, fmt, out_dir, allow_partial=False, cancel_event=None, timeout=300):
    """返回原有 (路径元组, 说明元组)；部分转换在说明中报告准确条数。"""
    if fmt == "hc22000":
        fmt = "22000"
    if fmt not in _FORMAT_LABELS:
        return (), (f"不支持的导出格式：{fmt}",)
    if not str(out_dir or "").strip():
        return (), ("导出目录为空，请选择输出目录。",)
    targets = tuple(targets or ())
    deadline = time.monotonic() + timeout

    def check():
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("已取消导出；此前已发布的文件保留。")
        if time.monotonic() >= deadline:
            raise TimeoutError("导出超过时间上限；此前已发布的文件保留。")

    # 默认全选目标必须都能完整导出，不能在未同意时默默丢掉整个目标。
    if not allow_partial:
        blocked = []
        for target in targets:
            try:
                check()
                if fmt == "source":
                    if not target.source or not Path(target.source).is_file():
                        raise ValueError("原始文件缺失或已被移动。")
                    if Path(target.source).stat().st_size > _MAX_SOURCE_BYTES:
                        raise ValueError("原始文件超过 64 MiB 导出上限，请拆分后导出。")
                else:
                    valid, rejected, reason = _qualify(target, fmt, check=check)
                    if not valid or rejected:
                        raise ValueError(f"可导出 {valid} 条，不能导出 {rejected} 条。{reason}")
            except (OSError, ValueError) as exc:
                blocked.append(f"{target.ssid or '目标'}：{exc}")
                if isinstance(exc, (InterruptedError, TimeoutError)):
                    break
        if blocked:
            return (), tuple(blocked) + ("未导出任何目标；部分转换必须显式允许。",)
    root = Path(str(out_dir or ""))
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return (), (f"无法创建导出目录：{exc}",)
    exported, notes = [], []
    for target in targets or ():
        name = str(target.ssid or "") or "目标"
        temp = None
        try:
            check()
            stem = safe_result_stem(name, target.bssid)
            source = Path(str(target.source or ""))
            suffix = source.suffix if fmt == "source" else "." + fmt
            fd, filename = tempfile.mkstemp(prefix=".export-", suffix=".tmp", dir=root)
            temp = Path(filename)
            with os.fdopen(fd, "wb") as handle:
                if fmt == "source":
                    with source.open("rb") as original:
                        before = os.fstat(original.fileno())
                        size = 0
                        while True:
                            check()
                            chunk = original.read(1024 * 1024)
                            if not chunk:
                                break
                            size += len(chunk)
                            if size > _MAX_SOURCE_BYTES:
                                raise ValueError("原始文件超过 64 MiB 导出上限，请拆分后导出。")
                            handle.write(chunk)
                        after = os.fstat(original.fileno())
                        current = source.stat()
                        if any((item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns) !=
                               (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                               for item in (after, current)):
                            raise ValueError("原始文件在复制期间发生变化，请重新预检后导出。")
                    detail = "已原样导出。"
                else:
                    valid, rejected, reason = _qualify(target, fmt, handle, check)
                    if not valid or (rejected and not allow_partial):
                        raise ValueError(f"可导出 {valid} 条，不能导出 {rejected} 条。{reason}"
                                         + (" 需要显式允许部分转换。" if valid and rejected else ""))
                    detail = f"{'部分转换' if rejected else '已导出'}：导出 {valid} 条，跳过 {rejected} 条。"
                    if rejected:
                        detail += reason
                handle.flush()
                os.fsync(handle.fileno())
            check()
            out = unique_result_path(root, stem, suffix)
            temp.rename(out)
            temp = None
            exported.append(str(out.absolute()))
            notes.append(f"{name}：{detail}")
        except (OSError, RuntimeError, ValueError) as exc:
            notes.append(f"{name}：{exc}")
            if isinstance(exc, (InterruptedError, TimeoutError)):
                break
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError as exc:
                    notes.append(f"临时文件清理失败：{temp}；{exc}。请检查权限后手动清理。")
    return tuple(exported), tuple(notes)


class ExportBackgroundJob(CrackBackgroundJob):
    """复用服务已有辅助任务槽和取消/退出契约，只执行导出领域操作。

    start_for 在主线程登记；settled 在主线程清理后通知弹窗。服务持有任务，
    页面销毁不终止线程；预检和导出都不执行电源动作。
    """

    settled = Signal(object)

    def start_for(self, service):
        if service.is_busy or service._shutting_down:
            return False
        self._service = service
        self.setParent(service)
        self.completed.connect(self._finish, Qt.QueuedConnection)
        service._background_job = self
        service.snapshot = replace(service.snapshot, task_state="starting",
                                   progress=CrackProgress(title="正在预检导出" if self.kind == "preflight" else "正在导出"))
        service.snapshotChanged.emit(service.snapshot)
        service.activityChanged.emit()
        try:
            self.start()
        except Exception as exc:
            self.error = str(exc)
            self._finish(self)
            return False
        return True

    def _run(self):
        try:
            if self.kind == "preflight":
                deadline = time.monotonic() + 300

                def check():
                    if self.cancel.is_set():
                        raise InterruptedError("导出预检已取消。")
                    if time.monotonic() >= deadline:
                        raise TimeoutError("导出预检超过时间上限。")

                self.result = tuple(available_formats(t, True, check) for t in self.arguments[0])
            else:
                self.result = export_targets(*self.arguments, cancel_event=self.cancel)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self.completed.emit(self)

    @Slot(object)
    def _finish(self, job):
        service = self._service
        if service._background_job is not self:
            return
        service._background_job = None
        cancelled = self.cancel.is_set() or service._shutting_down
        service.snapshot = replace(service.snapshot, task_state="failed" if self.error and not cancelled else "idle",
                                   progress=CrackProgress(), last_error=self.error if not cancelled else "")
        if self.error and not cancelled:
            service.messageGenerated.emit(f"导出操作失败：{self.error}", "error")
        if self.kind == "export" and self.result is not None:
            paths, notes = self.result
            for note in notes:
                service.messageGenerated.emit(note, "info")
            service.messageGenerated.emit(
                f"{'导出已取消' if cancelled else '导出结果'}：选中 {len(self.arguments[0])} 个目标，"
                f"已输出 {len(paths)} 个文件；未输出 {len(self.arguments[0]) - len(paths)} 个目标。"
                f"输出目录：{self.arguments[2]}",
                "warning" if cancelled or len(paths) != len(self.arguments[0]) or self.arguments[3] else "info")
        service.snapshotChanged.emit(service.snapshot)
        self.settled.emit(self)
        service.activityChanged.emit()
        self.deleteLater()


__all__ = ["available_formats", "export_targets", "ExportBackgroundJob"]
