"""字典来源健康报告与启动预检；只探测元数据和少量字节。"""

import os
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal


def path_key(path):
    """词法路径身份，不访问可能离线的存储设备。"""
    return os.path.normcase(os.path.abspath(str(path)))


class DictionarySourceUnavailable(Exception):
    """仅表示来源读取失败，不能包装缓存、检查点或安全策略错误。"""

    def __init__(self, path, reason):
        self.path = str(path)
        self.reason = str(reason)
        super().__init__(f"字典不可读取：{path}；{reason}。请检查路径、权限或恢复原文件。")


def source_call(path, operation, *args):
    """只在一个来源读取操作的边界转换 I/O 异常。"""
    try:
        return operation(*args)
    except InterruptedError:
        raise
    except OSError as exc:
        raise DictionarySourceUnavailable(path, exc) from exc


@dataclass(frozen=True)
class ProbeRequest:
    sources: tuple
    performance: str = "balanced"
    timeout_seconds: float = 15


def probe_sources(request, cancel, progress):
    """独立进程枚举来源并读取首字节；格式及安全校验失败直接拒绝。"""
    from .dictionary_sources import resolve_dictionary_sources
    failures = {}

    def unavailable(error):
        failures[path_key(error.path)] = str(error)

    from modules.config_services.capture_settings_manager import CaptureSettingsManager
    usable, roots, tested = [], {}, set()
    for source in request.sources:
        names = resolve_dictionary_sources((source,), cancel, allow_empty=True, unavailable=unavailable)
        name = source["path"] if isinstance(source, dict) else source
        root = path_key(CaptureSettingsManager.resolve_path(name))
        for name in names:
            if cancel.is_set():
                raise InterruptedError("字典预检已取消。")
            if path_key(name) in tested:
                continue
            tested.add(path_key(name))
            try:
                with source_call(name, Path(name).open, "rb") as stream:
                    source_call(name, stream.read, 1)
                usable.append(name)
            except DictionarySourceUnavailable as exc:
                unavailable(exc)
        members = [path_key(name) for name in names]
        members.extend(key for key in failures if key == root or key.startswith(root + os.sep))
        roots[root] = tuple(dict.fromkeys((*roots.get(root, ()), *members)))
    return {"paths": tuple(usable), "failures": failures, "roots": roots}


def preflight_sources(sources, cancel):
    """复用有界 spawn 所有权；单个慢来源不阻止后续来源检查。"""
    from .wordlist_process import run_isolated
    paths, failures, roots = [], {}, {}
    deadline = time.monotonic() + 60
    batches = [tuple(sources[index:index + 32]) for index in range(0, len(sources), 32)]
    while batches:
        batch = batches.pop(0)
        if cancel.is_set():
            raise InterruptedError("字典预检已取消。")
        source = batch[0]
        name = source["path"] if isinstance(source, dict) else source
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        root = path_key(CaptureSettingsManager.resolve_path(name))
        if time.monotonic() >= deadline:
            for entry in batch:
                name = entry["path"] if isinstance(entry, dict) else entry
                failures[path_key(CaptureSettingsManager.resolve_path(name))] = "字典预检超过总期限，请检查存储设备后重试。"
            continue
        cancel.wake.clear()
        if cancel.is_set():
            raise InterruptedError("字典预检已取消。")
        # 隔离器的非 I/O 错误保持致命；不能将安全拒绝降为可跳过。
        try:
            result = run_isolated(ProbeRequest(batch, timeout_seconds=min(15, deadline - time.monotonic())),
                                  cancel, lambda _payload: None, probe_sources)
        except TimeoutError:
            if cancel.is_set():
                raise InterruptedError("字典预检已取消。")
            if len(batch) > 1:
                batches[0:0] = [(entry,) for entry in batch]
            else:
                failures[root] = f"字典读取超时：{name}。请检查存储设备后重试。"
            continue
        paths.extend(result["paths"])
        failures.update(result["failures"])
        for root, members in result["roots"].items():
            roots[root] = tuple(dict.fromkeys((*roots.get(root, ()), *members)))
    return {"paths": tuple(dict.fromkeys(paths)), "failures": failures, "roots": roots}


class DictionaryAvailability(QObject):
    """常驻服务拥有健康状态和预检确认；页面只订阅，不持有后台任务。"""

    changed = Signal()
    confirmationRequested = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.health = {}
        self.roots = {}
        self.pending = None

    def clear(self):
        self.health = {}
        self.roots = {}
        self.pending = None
        self.changed.emit()

    def publish(self, worker, report):
        if worker is not self.parent()._worker or worker._cancel.is_set():
            return
        self.roots = report["roots"]
        self.update_health(report["failures"])
        if report["failures"] and (report["paths"] or worker._mask or report.get("has_ssid_candidates")):
            self.pending = (worker, report)
            self.confirmationRequested.emit(self.pending)
        else:
            worker._preflight_decision.set()

    def update_health(self, failures):
        """将运行期成员失败同步回其来源文件夹行。"""
        self.health.update(failures)
        for root, children in self.roots.items():
            reasons = [failures[key] for key in children if key in failures]
            if reasons:
                self.health[root] = "\n".join(reasons)
        self.changed.emit()

    def decide(self, pending, accepted):
        """确认绑定本次 worker；取消或旧页面回调不能重启队列。"""
        if pending is not self.pending:
            return
        self.pending = None
        worker, _report = pending
        if not accepted:
            worker.runner_request_stop()
        worker._preflight_decision.set()
