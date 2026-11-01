"""下载完成后的有界后台验签和状态列结果展示。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import time
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot
from modules.platform_services.file_signature import inspect_signature, SUPPORTED_SUFFIXES
from .download_status import STATUS_DONE, STATUS_EXISTING_FILE

LABELS = {
    "pending": "正在验证签名",
    "valid": "数字签名有效",
    "unsigned": "文件未签名",
    "invalid": "数字签名异常",
    "unavailable": "无法验证签名",
    "unsupported": "不适用签名检查",
}

def signature_summary(results):
    """汇总单文件或多文件结果，不把未检查的文件显示成有效。"""
    states = {result["status"] for _, result in results}
    status = next((s for s in ("invalid", "unavailable", "unsigned", "unsupported", "valid") if s in states), "unavailable")
    text = LABELS[status]
    if len(states) > 1:
        text = "签名检查：部分文件异常" if "invalid" in states else "签名检查：结果不一致"
    lines = []
    for path, result in results:
        line = f'{Path(path).name}: {LABELS.get(result["status"], LABELS["unavailable"])}'
        if result.get("publisher"):
            line += "；发布者：" + result["publisher"]
        if result.get("detail"):
            line += "；" + result["detail"]
        lines.append(line)
    lines.append("仅检查签名有效性，不核对指定厂商；签名有效不代表软件绝对安全。")
    if "unsupported" in states:
        lines.append("压缩包等文件需另行核对内部程序或官方校验信息。")
    theme = "done" if states == {"valid"} else "check_failed" if "invalid" in states else "manual_decision"
    return {"text": text, "theme": theme, "detail": "\n".join(lines)[:16000]}

def _cancel_jobs(jobs, executor):
    """取消页面拥有的任务，不在界面线程等待子进程。"""
    for entry in list(jobs.values()):
        entry["cancel"].set()
        entry["future"].cancel()
    jobs.clear()
    if executor:
        executor.shutdown(wait=False, cancel_futures=True)

def _inspect_batch(paths, cancel):
    """后台逐文件检查，整批最多等待六十秒，取消时立即停止后续文件。"""
    results = []
    deadline = time.monotonic() + 60
    for path in paths:
        if cancel.is_set():
            return []
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            result = {"status": "unavailable", "detail": "批次验签超时，此文件未完成检查"}
        else:
            result = inspect_signature(path, cancel=cancel, timeout=min(30, remaining))
        if cancel.is_set():
            return []
        results.append((path, result))
    return results

class DownloadSignatureController(QObject):
    """页面拥有的验签队列；最多两个并发、六十四个排队项，结果只更新原下载行。"""
    result_ready = Signal(str, str, object)

    def __init__(self, page):
        super().__init__(page)
        self._page = page
        self._jobs = {}
        self._executor = None
        self._closed = False
        self.result_ready.connect(self._finish)
        jobs = self._jobs
        resources = []
        self._resources = resources
        def close(*_):
            for pool in resources:
                _cancel_jobs(jobs, pool)
        self.destroyed.connect(close)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)

    def start(self, row, paths):
        """接收已完整下载的路径，立即显示检查状态，不阻塞下载。"""
        sid = row["id"]
        self.cancel(sid)
        if self._closed:
            return
        paths = tuple(dict.fromkeys(str(p) for p in paths))
        if not paths:
            return
        if all(Path(p).suffix.lower() not in SUPPORTED_SUFFIXES for p in paths):
            row["_download_signature"] = signature_summary([(p, {"status": "unsupported"}) for p in paths])
            self._refresh(row)
            return
        if len(self._jobs) >= 64:
            row["_download_signature"] = {"text": LABELS["unavailable"], "theme": "manual_decision",
                "detail": "签名检查队列已满，请稍后重试下载以重新检查"}
            self._refresh(row)
            return
        row["_download_signature"] = {"text": LABELS["pending"], "theme": "manual_decision", "detail": LABELS["pending"]}
        self._refresh(row)
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="WinBoxSignature")
            self._resources.append(self._executor)
        cancel = Event()
        token = uuid4().hex
        future = self._executor.submit(_inspect_batch, paths, cancel)
        self._jobs[sid] = {"row": row, "cancel": cancel, "token": token, "future": future}
        signal = self.result_ready
        def done(completed):
            if cancel.is_set():
                return
            try:
                results = completed.result()
            except Exception as exc:
                results = [(p, {"status": "unavailable", "detail": str(exc)[:500]}) for p in paths]
            if not cancel.is_set():
                try:
                    signal.emit(sid, token, results)
                except RuntimeError:
                    # The QObject can be deleted between the cancellation check and emit.
                    cancel.set()
        future.add_done_callback(done)

    def cancel(self, sid):
        """取消该行旧任务，不使旧结果覆盖新下载。"""
        entry = self._jobs.pop(sid, None)
        if entry:
            entry["cancel"].set()
            entry["future"].cancel()

    def cancel_all(self):
        """刷新列表时取消所有旧行验签，释放引用。"""
        for sid in list(self._jobs):
            self.cancel(sid)

    @Slot()
    def close(self):
        """应用退出时取消子进程并关闭队列。"""
        self._closed = True
        _cancel_jobs(self._jobs, self._executor)

    @Slot(str, str, object)
    def _finish(self, sid, token, results):
        entry = self._jobs.get(sid)
        if not entry or entry["token"] != token:
            return
        self._jobs.pop(sid)
        row = entry["row"]
        if self._page.row_by_id.get(sid) is not row or row.get("status") not in (STATUS_DONE, STATUS_EXISTING_FILE):
            return
        row["_download_signature"] = signature_summary(results)
        self._refresh(row)

    def _refresh(self, row):
        """只刷新本行状态单元格，复用当前主题样式。"""
        index = self._page._row_for_data(row)
        if index is not None:
            self._page.table.setCellWidget(index, 6, self._page._build_status_widget(row))
