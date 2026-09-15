"""密码文档统一写入与后台补导出；不删除或覆盖已发布文档。"""

import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
import time
from dataclasses import replace

from PySide6.QtCore import Slot

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .export_package import ExportBackgroundJob
from .models import CrackProgress
from .target_groups import group_result_directory


def write_password_file(target, password, output_dir, groups, *, encoded=False):
    """按现有三行格式在所属分组独占发布；失败仅移除本次暂存。"""
    from modules.capture_services.openwrt.result_converter import final_results_dir, safe_result_stem, unique_result_path
    root = CaptureSettingsManager.normalized_crack_output_dir(output_dir)
    directory = group_result_directory(final_results_dir(root), target.group_id, groups)
    stem = safe_result_stem(target.ssid or Path(target.source).stem, "")
    if PureWindowsPath(stem).is_reserved():
        stem = "_" + stem
    path = unique_result_path(directory, f"{stem}-crack", ".txt")
    clean = str(password or "")
    if encoded:
        if not re.fullmatch(r"\$HEX\[(?:[0-9a-fA-F]{2})+\]", clean):
            raise ValueError("结果口令的十六进制表示无效，请检查计算后端。")
    elif any(character in clean for character in "\r\n\t") or clean.startswith("$HEX["):
        clean = "$HEX[" + clean.encode("utf-8").hex() + "]"
    fields = [str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")
              for value in (target.ssid, Path(target.source).name)]
    fd, filename = tempfile.mkstemp(dir=directory, prefix=".crack-", suffix=".tmp")
    temporary = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(f"信号名称：{fields[0]}\n文件名称：{fields[1]}\n密码：{clean}\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.rename(path)
    finally:
        temporary.unlink(missing_ok=True)
    return str(path)


class PasswordExportJob(ExportBackgroundJob):
    """复用辅助任务槽，在后台补导出冻结的密码；取消保留已发布文档。"""

    def _run(self):
        rows, output_dir, groups = self.arguments
        paths, failures = {}, []
        deadline = time.monotonic() + 300
        try:
            for target, password, encoded in rows:
                if self.cancel.is_set():
                    break
                if time.monotonic() >= deadline:
                    failures.append("导出超过时间上限，未处理的信号可以再次导出。")
                    break
                if not password:
                    failures.append(f"{target.ssid or target.target_id}：未保存密码，旧结果也不可读取。")
                    continue
                try:
                    paths[target.target_id] = write_password_file(target, password, output_dir, groups, encoded=encoded)
                except (OSError, ValueError) as exc:
                    failures.append(f"{target.ssid or target.target_id}：{exc}；请检查输出路径与权限。")
            self.result = paths, failures
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self.result = paths, failures
        finally:
            self.completed.emit(self)

    @Slot(object)
    def _finish(self, job):
        service = self._service
        if service._background_job is not self:
            return
        paths, failures = self.result or ({}, [])
        service.snapshot = replace(service.snapshot, targets=tuple(
            replace(t, result_file=paths[t.target_id],
                    note="已跑出，见结果文件。" if t.status == "cracked" else t.note)
            if t.target_id in paths else t for t in service.snapshot.targets))
        service._persist_targets()
        cancelled = self.cancel.is_set() or service._shutting_down
        total = len(self.arguments[0])
        summary = (f"密码文档{'导出已取消' if cancelled else '导出完成'}：已导出 {len(paths)}/{total} 个信号。"
                   "旧文档均保留，同名文档另存。")
        if paths:
            summary += "\n保存目录：" + "、".join(dict.fromkeys(str(Path(p).parent) for p in paths.values()))
        for note in failures:
            service.messageGenerated.emit(note, "warning")
        if self.error:
            service.messageGenerated.emit(self.error, "error")
        service.messageGenerated.emit(summary, "warning" if failures or cancelled or self.error else "success")
        service._background_job = None
        service.snapshot = replace(service.snapshot, task_state="failed" if self.error or service._state_error else "idle",
                                   progress=CrackProgress(), last_error=service._state_error or self.error)
        self.arguments = ()  # 释放冻结密码副本。
        service.snapshotChanged.emit(service.snapshot)
        service.targetsChanged.emit()
        if not service._shutting_down:
            service.taskFinishedNotice.emit("密码文档导出", summary + (f"\n有 {len(failures)} 项未导出，原因见信息窗口。" if failures else ""))
        self.settled.emit(self)
        service.activityChanged.emit()
        self.deleteLater()
