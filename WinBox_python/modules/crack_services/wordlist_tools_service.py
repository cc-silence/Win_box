"""字典去重常驻服务：偏好、冻结请求、取消和清理后的快照回放。"""

import copy
import logging
from collections import deque
from threading import Lock
import time
from uuid import uuid4
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .wordlist_process import ProcessCancellation, run_isolated


class _WordlistWorker(QThread):
    """执行一个文件任务；结果在 run 返回后由 finished 交回服务线程。"""

    progress = Signal(object, object)

    def __init__(self, request, parent, operation=None):
        super().__init__(parent)
        self.request = request
        self.cancel = ProcessCancellation()
        self.result = None
        self.error = ""
        self.cancelled = False
        self.pause_requested = False
        self.discard_only = False
        self.operation = operation
        self._progress_lock = Lock()
        self._latest_progress = None
        self._source_results = {}
        self._progress_pending = False
        self._last_progress = float("-inf")

    def _deliver_progress(self, payload):
        """合并最新进度，最多一个通知在途；工作线程不等待界面确认。"""
        now = time.monotonic()
        with self._progress_lock:
            self._latest_progress = {key: value for key, value in payload.items() if key != "source_result"}
            if "source_result" in payload:
                row = payload["source_result"]
                self._source_results[row.get("source_index", row["source"])] = row
            if self._progress_pending or now - self._last_progress < 0.75:
                return
            self._progress_pending = True
            self._last_progress = now
        self.progress.emit(self, None)

    def take_progress(self):
        """主线程原子取走最新值，释放下一次通知资格。"""
        with self._progress_lock:
            self._progress_pending = False
            payload = dict(self._latest_progress or {})
            if self._source_results:
                payload["source_results"] = tuple(self._source_results.values())
                self._source_results.clear()
            return payload

    def run(self):
        from .wordlist_operations import WordlistCancelled
        try:
            if self.discard_only:
                from .wordlist_resume import discard_checkpoint
                discard_checkpoint(self.request)
                self.cancelled = True
                return
            if self.operation is None:
                self.result = run_isolated(self.request, self.cancel, self._deliver_progress)
            else:
                self.result = run_isolated(self.request, self.cancel, self._deliver_progress, self.operation)
            if getattr(self.request, "resume_dir", ""):
                from .wordlist_resume import discard_checkpoint
                discard_checkpoint(self.request)
        except WordlistCancelled:
            self.cancelled = True
            if getattr(self.request, "resume_dir", "") and not self.pause_requested:
                from .wordlist_resume import discard_checkpoint
                try:
                    discard_checkpoint(self.request)
                except (OSError, ValueError) as exc:
                    self.error = f"清理暂停数据失败：{exc}；请检查输出目录。"
        except TimeoutError as exc:
            if getattr(self.request, "resume_dir", ""):
                self.pause_requested = self.cancelled = True
            else:
                self.error = f"文件处理超过时限：{exc}；请缩小输入后重试。"
        except Exception as exc:
            logging.getLogger(__name__).exception("Wordlist operation failed")
            self.error = f"文件处理失败：{exc}。请检查输入文件、输出目录权限和剩余空间后重试。"


class WordlistToolsService(QObject):
    """由 CrackService 拥有；页面可随时释放，所有状态仅在主线程合并。"""

    snapshotChanged = Signal(object)
    preferencesChanged = Signal(object)
    activityChanged = Signal()
    messageGenerated = Signal(int, str, str)
    store_key = "wordlist_tools"
    normalize_preferences = staticmethod(CaptureSettingsManager.normalize_wordlist_tools)

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self._manager = None
        self._initialized = False
        self._shutting_down = False
        self._worker = None
        self._messages = deque(maxlen=500)
        self._message_id = 0
        self._preferences = self.normalize_preferences({})
        self._snapshot = {"state": "idle", "phase": "", "current": 0, "total": 0,
                          "detail": "选择字典后开始处理。", "result": None, "error": ""}

    @property
    def is_busy(self):
        return self._worker is not None or self._owner.maintenance_active

    @property
    def has_running_task(self):
        """区别真实文件任务和由所有者维护引起的暂时禁用。"""
        return self._worker is not None

    @property
    def has_resume(self):
        """暂停进度独立于运行槽，退出时不等待一个已停止的任务。"""
        return bool(self._preferences.get("resume_dir"))

    @property
    def snapshot(self):
        return copy.deepcopy(self._snapshot)

    @property
    def preferences(self):
        return copy.deepcopy(self._preferences)

    @property
    def messages(self):
        return tuple(self._messages)

    def log(self, text, level="info"):
        """独立有界消息记录与终端输出；每条最多 8 KiB，不含密码正文。"""
        text = str(text)[:8192]
        self._message_id += 1
        entry = (self._message_id, text, level)
        self._messages.append(entry)
        logger = logging.getLogger(__name__)
        getattr(logger, {"success": "info", "warning": "warning", "error": "error"}.get(level, "info"))(text)
        self.messageGenerated.emit(*entry)

    def initialize(self, preferences):
        """首次加载偏好；重建页面不能覆盖常驻状态。"""
        if not self._initialized:
            self._preferences = self.normalize_preferences(preferences)
            if self.has_resume:
                self._snapshot.update(state="paused", phase="有未完成的去重任务",
                                      detail="点击继续会核对原字典并恢复进度；点击停止会放弃本次任务。")
            self._initialized = True

    def configure_store(self, manager):
        """绑定现有配置存储一次，页面不存在时也能保存工具偏好。"""
        if self._manager is None:
            self.initialize(manager.load()["crack"][self.store_key])
            self._manager = manager

    def set_preferences(self, preferences):
        """标准化并保存偏好；保存失败保留原偏好并向调用页面抛出原因。"""
        data = self.normalize_preferences(preferences)
        execution_changed = any(data[key] != self._preferences[key] for key in data
                                if key not in {"splitter_sizes", "input_table_height", "resume_dir"})
        if (self.is_busy or self._shutting_down or self.has_resume) and execution_changed:
            raise ValueError("文件任务正在运行或退出，请等待清理完成后修改设置。")
        if self._manager is not None and data != self._preferences:
            saved = self._manager.load()
            saved["crack"][self.store_key] = data
            self._manager.save(saved)
        self._preferences = data
        self._initialized = True
        self.preferencesChanged.emit(self.preferences)

    def start_async(self):
        """冻结已保存偏好并启动后台任务；路径存在性及内容检查由后端执行。"""
        if self._shutting_down or self._owner._shutting_down or self.is_busy:
            return False
        from .wordlist_operations import WordlistRequest
        from modules.config_services.verified_result_paths import resolve_result_path
        data = self.preferences
        if not data["inputs"]:
            raise ValueError("输入列表为空，请添加至少一个本地字典文件。")
        if data["operation"] == "compare" and not data["target"]:
            raise ValueError("目标 B 为空，请选择一个要过滤并另存结果的字典文件。")
        if not data["output_dir"]:
            raise ValueError("输出目录为空，请选择保存结果的位置。")
        paths = tuple(resolve_result_path(path) for path in data["inputs"])
        output = resolve_result_path(data["output_dir"]) if data["output_dir"] else ""
        target = resolve_result_path(data["target"]) if data["target"] else ""
        if not all(paths) or (data["operation"] == "compare" and not target) or not output:
            raise ValueError("文件路径无效；请选择本地绝对路径或已知便携令牌，不支持网络、设备、保留名和越界路径。")
        if data["operation"] in ("auto", "merge") and not data.get("resume_dir"):
            data["resume_dir"] = str(Path(output) / (".wordlist-resume-" + uuid4().hex))
            self.set_preferences(data)
        request = WordlistRequest(
            operation=data["operation"],
            inputs=paths, output_dir=output, target=target,
            performance=data["performance"],
            memory_mb=data["memory_mb"], split_mode=data["split_mode"],
            split_value=data["split_parts"] if data["split_mode"] == "parts" else data["split_size_mb"] * 1024 * 1024,
            filter_length=data["filter_length"] and data["operation"] in ("auto", "merge"),
            min_length=data["min_length"], max_length=data["max_length"],
            filter_chinese=data["filter_chinese"] and data["operation"] in ("auto", "merge"),
            resume_dir=resolve_result_path(data["resume_dir"]) if data.get("resume_dir") else "",
        )
        return self._start_request(request, f"字典任务开始：{data['operation']}；性能档位：{data['performance']}；参考/输入文件 {len(data['inputs'])} 个。")

    def pause_async(self):
        """请求暂停去重；子进程退出后保留事务进度，不在主线程等待。"""
        if self._worker is None or not self.has_resume or self._worker.discard_only:
            return False
        self._worker.pause_requested = True
        self._worker.cancel.set()
        self._snapshot.update(state="pausing", phase="正在暂停", detail="等待保存的进度安全关闭，原字典不变。")
        self.snapshotChanged.emit(self.snapshot)
        return True

    def _start_request(self, request, description, operation=None):
        """共享文件任务生命周期；具体请求和终局解释由业务服务提供。"""
        job = self._owner._background_job
        if job is not None and job.kind == "power":
            self.log("电源动作正在执行，请等待完成后再启动文件任务。", "warning")
            return False
        worker = _WordlistWorker(request, self, operation)
        worker.progress.connect(self._on_progress, Qt.QueuedConnection)
        worker.finished.connect(self._on_finished, Qt.QueuedConnection)
        self._worker = worker
        self._running_title = {"merge": "去重中", "auto": "去重中", "concatenate": "合并中",
                               "split": "拆分中", "compare": "比对中"}.get(getattr(request, "operation", ""), "转换中")
        if getattr(request, "probe", False):
            self._running_title = "检查中"
        self._snapshot = {"state": "running", "phase": self._running_title, "current": 0,
                          "total": 0, "detail": "正在检查文件。", "result": None, "error": ""}
        # 先登记取消句柄，再发布活动信号，启动通知中立即取消仍然有效。
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()
        self.log(description)
        try:
            worker.start()
        except Exception as exc:
            worker.error = f"无法启动文件任务：{exc}。请检查系统资源后重试。"
            self._on_finished()
            return False
        return True

    def stop_async(self):
        """只设置取消事件；清理完成前持续占用活动状态，不阻塞主线程。"""
        if self._worker is None:
            if not self.has_resume:
                return False
            from .wordlist_operations import WordlistRequest
            from modules.config_services.verified_result_paths import resolve_result_path
            data = self.preferences
            request = WordlistRequest(data["operation"], (), resolve_result_path(data["output_dir"]),
                resume_dir=resolve_result_path(data["resume_dir"]))
            worker = _WordlistWorker(request, self)
            worker.discard_only = True
            worker.finished.connect(self._on_finished, Qt.QueuedConnection)
            self._worker = worker
            self._snapshot.update(state="stopping", phase="正在停止", detail="正在清理本次暂停数据，原字典和以前的结果保留。")
            self.snapshotChanged.emit(self.snapshot)
            self.activityChanged.emit()
            try:
                worker.start()
            except RuntimeError as exc:
                worker.error = f"无法启动清理：{exc}。请稍后重试。"
                self._on_finished()
            return True
        self._worker.pause_requested = False
        self._worker.cancel.set()
        self._snapshot.update(state="stopping", phase="正在停止", detail="正在取消并清理本次临时文件。")
        self.snapshotChanged.emit(self.snapshot)
        self.log("已请求停止文件任务，正在等待清理。", "warning")
        return True

    @Slot(object, object)
    def _on_progress(self, worker, payload):
        if payload is None:
            payload = worker.take_progress()
        if worker is not self._worker or self._snapshot["state"] != "running":
            return
        self._snapshot.update({key: payload[key] for key in ("current", "total", "detail") if key in payload})
        self._snapshot["phase"] = self._running_title + " · " + payload.get("phase", "")
        self.log(f"{self._snapshot['phase']}：{self._snapshot['current']}/{self._snapshot['total']} {self._snapshot['detail']}")
        self.snapshotChanged.emit(self.snapshot)

    @Slot()
    def _on_finished(self):
        worker = self._worker
        if worker is None:
            return
        latest = worker.take_progress()
        self._snapshot.update({key: latest[key] for key in ("current", "total") if key in latest})
        cancelled = worker.cancelled or worker.cancel.is_set() or self._shutting_down
        state = "failed" if worker.error else "cancelled" if cancelled else "completed"
        if worker.pause_requested and worker.cancelled and not worker.error and self.has_resume:
            state = "paused"
        self._snapshot.update(state=state, result=worker.result, error=worker.error,
                              phase={"failed": "处理失败", "cancelled": "已取消", "completed": "处理完成", "paused": "已暂停"}[state],
                              detail=("进度已保留，可点击继续；退出软件后也能恢复。" if state == "paused" else
                                      worker.error or (("停止请求到达前结果已保存，文件保留。" if worker.result else "任务已取消，协作清理完成。") if cancelled else "结果已保存。")))
        self.log(self._snapshot["phase"] + "：" + self._snapshot["detail"],
                 "error" if worker.error else "warning" if cancelled else "success")
        if worker.result:
            result = worker.result
            self.log(f"读取目标/输入 {result['input_lines']} 行，保留 {result['output_lines']} 行，移除 {result['removed_lines']} 行；耗时 {result['elapsed_seconds']:.2f} 秒。", "success")
            if "filtered_lines" in result:
                self.log(f"过滤统计：按位数/中文规则移除 {result['filtered_lines']} 行；重复移除 {result['duplicate_lines']} 行。", "success")
            if "duplicate_files" in result:
                self.log(f"文件去重：跳过{result['duplicate_files']}个完全相同文件，减少密码解析 {result['skipped_input_bytes']} 字节；"
                         f"哈希读取 {result['hashed_input_bytes']} 字节，逐块核对读取 {result['verified_input_bytes']} 字节。"
                          "输入行数包含被跳过来源，移除行数包含规则过滤、文件重复和密码重复；自动去重仍为重复来源保留空输出。", "success")
            for path in result["files"][:8]:
                self.log(f"结果文件：{path}", "success")
            if len(result["files"]) > 8:
                self.log(f"共 {len(result['files'])} 个文件；其余结果请在目录查看：{result['output_dir']}", "success")
            if result.get("encoding_note"):
                self.log(result["encoding_note"], "warning")
        self._worker = None
        if self.has_resume and not worker.error and (worker.result or (worker.cancelled and not worker.pause_requested)):
            try:
                self.set_preferences(dict(self.preferences, resume_dir=""))
            except (OSError, ValueError) as exc:
                self.log(f"清除恢复记录失败：{exc}；请检查配置目录权限。", "error")
        worker.deleteLater()
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()

    def shutdown(self):
        """退出时禁止新任务并请求取消；所有者等待 activityChanged 后释放。"""
        self._shutting_down = True
        if self._worker is not None:
            if self.has_resume and not self._worker.discard_only and self._snapshot["state"] != "stopping":
                self.pause_async()
            else:
                self.stop_async()
