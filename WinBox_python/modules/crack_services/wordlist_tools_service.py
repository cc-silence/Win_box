"""字典去重常驻服务：偏好、冻结请求、取消和清理后的快照回放。"""

import copy
import logging
from collections import deque
from itertools import islice
from threading import Lock
import time
from uuid import uuid4
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .wordlist_process import ProcessCancellation, run_isolated
from .progress_metrics import format_duration_hms
from .wordlist_progress_stats import format_line_statistics


def _log_wordlist_milestones(service, worker, payload):
    """回放实际发生的文件边界，快速文件的开始事件也不会被快照覆盖。"""
    for row in payload.get("milestones", ()):
        if row["event"] == "duplicate_check_started":
            worker._logged_stages.add("文件去重")
            scope = f"（{row['scope']}）" if row.get("scope") else ""
            service.log(f"开始检测重复字典{scope}：{row['total']} 个文件；先比较大小，再核对同大小文件的内容。")
        elif row["event"] in ("hash_started", "source_started"):
            title = "开始核对文件内容" if row["event"] == "hash_started" else "开始读取字典"
            scope = f"（{row['scope']}）" if row.get("scope") else ""
            service.log(f"{title}{scope}（第 {row['ordinal']}/{row['total']} 个文件）：{row['source']}")
        elif row["event"] == "reference_completed":
            service.log(f"参考读取完成（第 {row['ordinal']}/{row['total']} 个文件）：{row['source']}；读取 {row['lines']} 行。")
        elif row["event"] == "compare_workers":
            service.log(f"对比索引工作进程：{row['workers']} 个；按完整密码内容核对，目标原始顺序及优先保留规则不变。")


def _log_dedup_stages(service, worker, payload):
    """每次执行只播报一次各阶段，不把百分比、文件名和耗时写成重复日志。"""
    if getattr(worker.request, "operation", "") not in ("auto", "merge", "compare", "filter"):
        return
    descriptions = {
        "文件去重": "核对重复字典文件",
        "准备分区": "读取字典并分区（尚未完成密码去重）",
        "分区去重": "并行去重（按完整密码内容比较）",
        "保存结果": "写出去重结果",
    }
    for stage in payload.get("stages", (payload.get("phase", ""),)):
        if not stage or stage in ("完成", "独立进程已启动") or stage in worker._logged_stages:
            continue
        worker._logged_stages.add(stage)
        service.log(f"任务阶段：{descriptions.get(stage, stage)}。")


def _log_dedup_results(service, payload):
    """只记录已提交的文件终态；普通实时快照不写成历史日志。"""
    rows = payload.get("source_results", ())
    if "source_result" in payload:
        rows = (*rows, payload["source_result"])
    for row in rows:
        if row.get("event") == "filter_written":
            service.log(f"文件过滤完成（第 {row['ordinal']}/{row['total']} 个文件）：{row['source']}；读取 {row['lines']} 行，保留 {row['kept']} 行，结果已保存。", "success")
        if row.get("event") == "result_written":
            service.log(f"文件去重完成（第 {row['ordinal']}/{row['total']} 个文件）：{row['source']}；读取 {row['lines']} 行，保留 {row['kept']} 行，结果已保存。", "success")
        if row.get("event") == "dedup_committed":
            service.log(
                f"文件去重完成（第 {row['ordinal']}/{row['total']} 个实际处理文件）：{row['source']}；"
                f"读取 {row['lines']} 行，保留 {row['kept']} 行。进度已保存，结果稍后统一写出。",
                "success")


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
        self._milestones = deque()
        self._logged_stages = set()
        self._progress_pending = False
        self._last_progress = float("-inf")

    def _deliver_progress(self, payload):
        """合并最新进度，最多一个通知在途；工作线程不等待界面确认。"""
        now = time.monotonic()
        with self._progress_lock:
            latest = {key: value for key, value in payload.items() if key not in ("source_result", "milestone")}
            if latest:
                self._latest_progress = latest
            if "source_result" in payload:
                row = payload["source_result"]
                self._source_results[row.get("source_index", row["source"])] = row
            if "milestone" in payload:
                self._milestones.append(payload["milestone"])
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
            if self._milestones:
                payload["milestones"] = tuple(self._milestones)
                self._milestones.clear()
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
    directoryOpened = Signal(str, str)
    store_key = "wordlist_tools"
    normalize_preferences = staticmethod(CaptureSettingsManager.normalize_wordlist_tools)

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self._manager = None
        self._allow_orphan_recovery = False
        self._initialized = False
        self._shutting_down = False
        self._worker = None
        self._messages = deque(maxlen=500)
        self._directory_request = None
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

    @property
    def working_directory(self):
        """返回进行中检查点目录；完成后返回结果目录。"""
        from modules.config_services.verified_result_paths import resolve_result_path
        result = self._snapshot.get("result") or {}
        if result.get("output_dir"):
            return str(result["output_dir"])
        if self.has_resume:
            return resolve_result_path(self._preferences.get("resume_dir", ""))
        return ""

    def _directory_candidates(self):
        """仅生成词法候选；不访问可能繁忙或离线的文件系统。"""
        from modules.config_services.verified_result_paths import resolve_result_path
        directory = self.working_directory
        if not directory:
            return []
        candidates = [directory]
        if self.has_resume and not (self._snapshot.get("result") or {}).get("output_dir"):
            output = resolve_result_path(self._preferences.get("output_dir", ""))
            if output and output != directory:
                candidates.append(output)
        return candidates

    def directory_for_open(self):
        """同步校验入口仅供后台或测试调用；界面使用异步打开入口。"""
        candidates = self._directory_candidates()
        if not candidates:
            return ""
        for candidate in candidates:
            if Path(candidate).is_dir():
                return candidate
        raise FileNotFoundError(f"目录不存在或已不可用：{candidates[-1]}。请检查目录是否已移动、删除或所在磁盘已断开。")

    @property
    def directory_open_active(self):
        """目录请求独立于去重任务槽，但应用退出仍须等待它结束。"""
        return self._directory_request is not None

    def open_directory_async(self):
        """立即返回；慢磁盘检查和系统打开均不进入 GUI 线程。"""
        from modules.platform_services.directory_open import DirectoryOpenRequest
        if self._shutting_down:
            return False
        if self.directory_open_active:
            self.log("正在打开目录，请稍候；最多等待 15 秒。")
            return False
        candidates = self._directory_candidates()
        if not candidates:
            self.directoryOpened.emit("", "当前没有可打开的工作或结果目录。")
            return False
        request = DirectoryOpenRequest(candidates, self)
        request.completed.connect(self._directory_opened)
        self._directory_request = request
        self.log("正在打开工作／结果目录，请稍候。")
        self.activityChanged.emit()
        request.start()
        return True

    def _directory_opened(self, directory, error):
        self._directory_request = None
        if not self._shutting_down:
            self.log(error if error else f"已请求 Windows 打开目录：{directory}", "error" if error else "info")
            self.directoryOpened.emit(directory, error)
        self.activityChanged.emit()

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
        """首次加载偏好，并从合法检查点恢复冻结表单与进度。"""
        if self._initialized:
            return
        self._preferences = self.normalize_preferences(preferences)
        recovered_or_changed = False
        if not self.has_resume and self._allow_orphan_recovery:
            recovered_or_changed = self._adopt_orphan_checkpoint()
        if self.has_resume:
            recovered_or_changed = self._restore_checkpoint_snapshot() or recovered_or_changed
        self._initialized = True
        if recovered_or_changed:
            self._persist_preferences()

    def _adopt_orphan_checkpoint(self):
        """配置引用丢失时，只在当前输出目录中找回最新的自有检查点。"""
        from .wordlist_operations import WordlistRequest
        from .wordlist_resume import inspect_checkpoint
        from modules.config_services.verified_result_paths import resolve_result_path
        output_text = resolve_result_path(self._preferences.get("output_dir", ""))
        if not output_text:
            return False
        output = Path(output_text)
        try:
            if not output.is_dir():
                return False
            stages = islice(output.glob(".wordlist-resume-*"), 64)
            candidates = []
            for stage in stages:
                if not stage.is_dir() or stage.is_symlink():
                    continue
                probe = WordlistRequest("merge", (), str(output), resume_dir=str(stage))
                try:
                    checkpoint = inspect_checkpoint(probe)
                    saved = checkpoint.get("request")
                    if (not isinstance(saved, dict)
                            or saved.get("operation") not in {"merge", "auto", "compare", "filter"}
                            or not isinstance(saved.get("inputs"), (list, tuple))
                            or not saved.get("inputs")
                            or Path(str(saved.get("output_dir", ""))) != output
                            or Path(str(saved.get("resume_dir", ""))) != stage):
                        continue
                    modified = (stage / "owner.json").stat().st_mtime_ns
                except (OSError, ValueError, TypeError):
                    continue
                candidates.append((modified, stage))
        except OSError:
            return False
        if not candidates:
            return False
        stage = max(candidates, key=lambda item: item[0])[1]
        self._preferences = self.normalize_preferences(
            dict(self._preferences, resume_dir=str(stage)))
        self.log("检测到上次未完成的字典任务，已恢复待处理列表和进度。", "warning")
        return True

    def _restore_checkpoint_snapshot(self):
        """启动时从磁盘检查点还原冻结表单和总体进度。"""
        from .wordlist_operations import WordlistRequest
        from .wordlist_resume import discard_checkpoint, inspect_checkpoint
        from modules.config_services.verified_result_paths import resolve_result_path
        resume_dir = resolve_result_path(self._preferences["resume_dir"])
        request = WordlistRequest(
            self._preferences["operation"], (),
            resolve_result_path(self._preferences["output_dir"]),
            resume_dir=resume_dir,
        )
        try:
            checkpoint = inspect_checkpoint(request)
            saved = checkpoint.get("request")
            if not isinstance(saved, dict):
                raise ValueError("暂停检查点已经不存在")
        except (OSError, ValueError) as exc:
            try:
                discard_checkpoint(request)
            except (OSError, ValueError):
                pass
            self._preferences = self.normalize_preferences(
                dict(self._preferences, resume_dir=""))
            self._snapshot.update(
                state="idle", phase="", current=0, total=0, error="",
                detail="上次暂停数据不完整，已放弃恢复；原字典未修改，可以重新开始处理。",
            )
            self.log(f"未恢复上次字典任务：{exc}；已清除失效的恢复状态。", "warning")
            return True
        keys = (
            "operation", "inputs", "output_dir", "target", "targets", "compare_inner_dedup",
            "dedup_prefer_large", "split_mode", "filter_length", "min_length",
            "max_length", "filter_chinese", "save_removed",
        )
        data = dict(
            self._preferences,
            **{key: saved.get(key, self._preferences[key]) for key in keys},
        )
        data["save_removed"] = bool(saved.get("save_removed", False))
        if data["split_mode"] == "parts":
            data["split_parts"] = saved.get("split_value", data["split_parts"])
        else:
            data["split_size_mb"] = max(
                1,
                int(saved.get(
                    "split_value", data["split_size_mb"] * 1048576,
                )) // 1048576,
            )
        data["resume_dir"] = resume_dir
        normalized = self.normalize_preferences(data)
        changed = normalized != self._preferences
        self._preferences = normalized
        self._snapshot.update(
            state="paused", phase="有未完成的字典任务",
            current=checkpoint["current"], total=checkpoint["total"], error="",
            detail=("已恢复待处理字典；点击继续后在后台恢复最近一次保存的进度。"
                    if checkpoint.get("pending_recovery") else
                    "已恢复待处理字典和最近一次保存的进度；点击继续即可接着处理。")
                    + ("\n" + format_line_statistics(checkpoint["line_statistics"])
                       if checkpoint.get("line_statistics") else "")
                    + f"\n耗时 {format_duration_hms(checkpoint.get('elapsed_seconds', 0))}",
        )
        return changed

    def _persist_preferences(self):
        """把服务拥有的标准化偏好原子写回同一配置文件。"""
        if self._manager is None:
            return
        saved = self._manager.load()
        saved["crack"][self.store_key] = self._preferences
        self._manager.save(saved)

    def configure_store(self, manager):
        """绑定现有配置存储一次，页面不存在时也能保存工具偏好。"""
        if self._manager is None:
            self._manager = manager
            default_path = CaptureSettingsManager().path
            self._allow_orphan_recovery = (
                manager.path.is_file() or manager.path == default_path)
            self.initialize(manager.load()["crack"][self.store_key])

    def set_preferences(self, preferences):
        """标准化并保存偏好；保存失败保留原偏好并向调用页面抛出原因。"""
        data = self.normalize_preferences(preferences)
        mutable = {"splitter_sizes", "input_table_height", "resume_dir", "after_action"}
        if not self.is_busy and not self._shutting_down:
            mutable.update(("performance", "memory_mb"))
        execution_changed = any(data[key] != self._preferences[key] for key in data
                                if key not in mutable)
        if (self.is_busy or self._shutting_down or self.has_resume) and execution_changed:
            raise ValueError("文件任务正在运行或退出，请等待清理完成后修改设置。")
        if self._manager is not None and data != self._preferences:
            saved = self._manager.load()
            saved["crack"][self.store_key] = data
            self._manager.save(saved)
        self._preferences = data
        self._initialized = True
        if self.store_key == "wordlist_tools":
            completion = self._owner.completion_action
            if completion.source == "wordlist":
                completion.preferences_changed(data.get("after_action", "none"))
            job = self._owner._background_job
            if (job is not None and job.kind == "power" and getattr(job, "power_source", "crack") == "wordlist"
                    and job.arguments != (data.get("after_action", "none"),)):
                job.cancel.set()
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
        compare_targets = list(dict.fromkeys(
            [path for path in data.get("targets", []) if isinstance(path, str) and path.strip()]))
        if data["operation"] == "compare":
            legacy = str(data.get("target", "") or "").strip()
            if legacy and legacy not in compare_targets:
                compare_targets.append(legacy)
            if not compare_targets:
                raise ValueError("目标字典为空，请添加至少一个要过滤并另存结果的字典文件。")
        if not data["output_dir"]:
            raise ValueError("输出目录为空，请选择保存结果的位置。")
        paths = tuple(resolve_result_path(path) for path in data["inputs"])
        output = resolve_result_path(data["output_dir"]) if data["output_dir"] else ""
        resolved_targets = tuple(resolve_result_path(path) for path in compare_targets)
        if not all(paths) or (data["operation"] == "compare" and not all(resolved_targets)) or not output:
            raise ValueError("文件路径无效；请选择本地绝对路径或已知便携令牌，不支持网络、设备、保留名和越界路径。")
        if data["operation"] == "filter" and not (data["filter_length"] or data["filter_chinese"]):
            raise ValueError("字典过滤需要至少勾选一项：位数限制或去掉包含汉字的密码。")
        if data["operation"] in ("auto", "merge", "compare", "filter") and not data.get("resume_dir"):
            data["resume_dir"] = str(Path(output) / (".wordlist-resume-" + uuid4().hex))
            self.set_preferences(data)
        request = WordlistRequest(
            operation=data["operation"],
            inputs=paths, output_dir=output,
            target=resolved_targets[0] if data["operation"] == "compare" and resolved_targets else "",
            targets=resolved_targets if data["operation"] == "compare" else (),
            compare_inner_dedup=bool(data.get("compare_inner_dedup", False)) and data["operation"] == "compare",
            dedup_prefer_large=bool(data.get("dedup_prefer_large", True)),
            save_removed=bool(data.get("save_removed", False)) and data["operation"] in ("auto", "merge", "compare", "filter"),
            performance=data["performance"],
            memory_mb=data["memory_mb"], split_mode=data["split_mode"],
            split_value=data["split_parts"] if data["split_mode"] == "parts" else data["split_size_mb"] * 1024 * 1024,
            filter_length=data["filter_length"] and data["operation"] in ("auto", "merge", "compare", "filter"),
            min_length=data["min_length"], max_length=data["max_length"],
            filter_chinese=data["filter_chinese"] and data["operation"] in ("auto", "merge", "compare", "filter"),
            resume_dir=resolve_result_path(data["resume_dir"]) if data.get("resume_dir") else "",
        )
        extra = f"；目标文件 {len(resolved_targets)} 个" if data["operation"] == "compare" else ""
        inner = "；目标内部去重开" if data["operation"] == "compare" and data.get("compare_inner_dedup") else ""
        return self._start_request(request, f"字典任务开始：{data['operation']}；性能档位：{data['performance']}；参考/输入文件 {len(data['inputs'])} 个{extra}{inner}。")

    def pause_async(self):
        """请求暂停去重；子进程退出后保留事务进度，不在主线程等待。"""
        if self._worker is None or not self.has_resume or self._worker.discard_only:
            return False
        self._worker.pause_requested = True
        self._worker.cancel.set()
        self._snapshot.update(state="pausing", phase="正在暂停", detail="等待保存的进度安全关闭，原字典不变。")
        self.snapshotChanged.emit(self.snapshot)
        return True

    def import_paths_async(self, key, paths):
        """目录扫描复用文件任务槽；来源列表由常驻服务持久保存。"""
        if key not in ("inputs", "targets") or not paths or self.is_busy or self.has_resume or self._shutting_down:
            return False
        from .wordlist_intake import IntakeRequest, collect_wordlist_paths
        return self._start_request(IntakeRequest(tuple(paths), key), "正在导入文件夹中的字典。", collect_wordlist_paths)

    def _finish_intake(self, worker):
        """扫描完成后只提交路径引用；失败或取消不改名单，页面释放不影响保存。"""
        cancelled = worker.cancelled or worker.cancel.is_set() or self._shutting_down
        self._worker = None
        if not cancelled and not worker.error and worker.result is not None:
            import os
            data = self.preferences
            key = worker.request.key
            paths = list(data[key])
            seen = {os.path.normcase(str(CaptureSettingsManager.conversion_path(p))) for p in paths}
            added = 0
            for path in worker.result["files"]:
                identity = os.path.normcase(path)
                if identity not in seen:
                    paths.append(path)
                    seen.add(identity)
                    added += 1
            try:
                self.set_preferences(dict(data, **{key: paths}))
                self.log(f"文件夹导入完成，新增 {added} 个字典；重复路径已跳过。", "success")
                for note in worker.result.get("notes", ()):
                    self.log(note, "warning")
            except (OSError, ValueError) as exc:
                worker.error = f"字典列表保存失败：{exc}。"
        detail = worker.error or ("已取消导入，原列表不变。" if cancelled else "字典文件夹导入完成。")
        self._snapshot.update(state="failed" if worker.error else "idle", phase="导入结束", detail=detail,
                              error=worker.error, current=0, total=0, result=None)
        if worker.error or cancelled:
            self.log(detail, "error" if worker.error else "warning")
        worker.deleteLater()
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()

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
                               "split": "拆分中", "compare": "比对中", "filter": "过滤中", "intake": "导入中"}.get(getattr(request, "operation", ""), "转换中")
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
        """放弃任务并异步清理临时文件和恢复进度；原始字典始终只读。"""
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
            self._snapshot.update(state="stopping", phase="正在取消", detail="正在删除本次任务的临时文件和已保存进度；原字典和以前的结果保留。")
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
        self._snapshot.update(state="stopping", phase="正在取消", detail="正在取消任务并删除临时文件和已保存进度。")
        self.snapshotChanged.emit(self.snapshot)
        self.log("已请求取消文件任务，正在等待安全清理。", "warning")
        return True

    @Slot(object, object)
    def _on_progress(self, worker, payload):
        if payload is None:
            payload = worker.take_progress()
        if worker is not self._worker:
            return
        _log_wordlist_milestones(self, worker, payload)
        _log_dedup_results(self, payload)
        if self._snapshot["state"] != "running":
            return
        _log_dedup_stages(self, worker, payload)
        self._snapshot.update({key: payload[key] for key in ("current", "total", "detail") if key in payload})
        self._snapshot["phase"] = self._running_title + " · " + payload.get("phase", "")
        if getattr(worker.request, "operation", "") not in ("auto", "merge", "compare", "filter"):
            self.log(f"{self._snapshot['phase']}：{self._snapshot['current']}/{self._snapshot['total']} {self._snapshot['detail']}")
        self.snapshotChanged.emit(self.snapshot)

    @Slot()
    def _on_finished(self):
        worker = self._worker
        if worker is None:
            return
        notice = ""
        if getattr(worker.request, "operation", "") == "intake":
            self._finish_intake(worker)
            return
        latest = worker.take_progress()
        _log_wordlist_milestones(self, worker, latest)
        if self._snapshot["state"] == "running":
            _log_dedup_stages(self, worker, latest)
        _log_dedup_results(self, latest)
        self._snapshot.update({key: latest[key] for key in ("current", "total") if key in latest})
        cancelled = worker.cancelled or worker.cancel.is_set() or self._shutting_down
        state = "failed" if worker.error else "cancelled" if cancelled else "completed"
        if worker.pause_requested and worker.cancelled and not worker.error and self.has_resume:
            state = "paused"
        self._snapshot.update(state=state, result=worker.result, error=worker.error,
                              phase={"failed": "处理失败", "cancelled": "已取消", "completed": "处理完成", "paused": "已暂停"}[state],
                              detail=("进度已保留，可点击继续；退出软件后也能恢复。" if state == "paused" else
                                      worker.error or (("取消请求到达前结果已保存，结果文件保留。" if worker.result else "任务已取消，临时文件和进度已清理。") if cancelled else "结果已保存。")))
        if state == "paused":
            from .wordlist_resume import inspect_checkpoint
            try:
                checkpoint = inspect_checkpoint(worker.request)
                self._snapshot.update(current=checkpoint["current"], total=checkpoint["total"])
                if checkpoint.get("line_statistics"):
                    self._snapshot["detail"] += "\n" + format_line_statistics(checkpoint["line_statistics"])
                self._snapshot["detail"] += f"\n耗时 {format_duration_hms(checkpoint.get('elapsed_seconds', 0))}"
            except (OSError, ValueError) as exc:
                self.log(f"暂停耗时摘要暂时无法读取：{exc}；已保存的任务进度保留。", "warning")
        self.log(self._snapshot["phase"] + "：" + self._snapshot["detail"],
                 "error" if worker.error else "warning" if cancelled else "success")
        if worker.result:
            result = worker.result
            from .wordlist_summary import skipped_summary
            self.log(skipped_summary(result))
            self.log(f"读取目标/输入 {result['input_lines']} 行，保留 {result['output_lines']} 行，移除 {result['removed_lines']} 行；耗时 {format_duration_hms(result['elapsed_seconds'])}。", "success")
            if "filtered_lines" in result:
                self.log(f"过滤统计：按位数/中文规则移除 {result['filtered_lines']} 行；重复移除 {result['duplicate_lines']} 行。", "success")
            if result.get("duplicate_policy") == "skip":
                self.log(f"文件去重：跳过 {result['duplicate_files']} 个完全相同文件；不再读取这些副本的密码行，也不生成副本结果或核对文件。行数仅统计实际参与处理的字典；原始文件未修改。", "success")
            elif "duplicate_files" in result and result.get("duplicate_files_output"):
                self.log(f"文件去重：识别 {result['duplicate_files']} 个完全相同文件，副本不再加入判重集合；为保存核对内容，仍逐行读取副本并分别保存重复及过滤内容。", "success")
            elif "duplicate_files" in result:
                self.log(f"文件去重：跳过{result['duplicate_files']}个完全相同文件，减少密码解析 {result['skipped_input_bytes']} 字节；"
                         f"哈希读取 {result['hashed_input_bytes']} 字节，逐块核对读取 {result['verified_input_bytes']} 字节。"
                          "输入行数包含被跳过来源，移除行数包含规则过滤、文件重复和密码重复；自动去重仍为重复来源保留空输出。", "success")
            for path in result["files"][:8]:
                self.log(f"结果文件：{path}", "success")
            if len(result["files"]) > 8:
                self.log(f"共 {len(result['files'])} 个文件；其余结果请在目录查看：{result['output_dir']}", "success")
            if result.get("encoding_note"):
                self.log(result["encoding_note"], "warning")
            if result.get("duplicate_files_output"):
                self.log("核对文件已保存：去掉的重复密码、过滤掉的密码。前者保留每次重复；后者保留过滤行及编码异常行的原始字节。", "success")
            elif result.get("filtered_files_output"):
                self.log("核对文件已保存到“过滤掉的密码”，保留过滤行及编码异常行的原始字节。", "success")
            skipped = result.get("skipped_sources", ())
            if skipped:
                self._snapshot["detail"] = (f"处理完成，跳过 {len(skipped)} 个不可用字典，详情见信息窗口。"
                                           if result["files"] else "所有字典均已跳过，没有生成字典结果。详情见信息窗口。")
                self.log(self._snapshot["detail"], "warning")
                for row in skipped:
                    self.log(f"已跳过：{row['path']}；{row['reason']}", "warning")
                notice = self._snapshot["detail"]
            issues = result.get("line_issues", {})
            if result.get("skipped_lines", 0) > 0:
                detail = f"跳过 {result['skipped_lines']} 行编码异常内容，后续行已继续读取。"
                self.log(detail, "warning")
                for path, row in issues.items():
                    if row.get("skipped_lines", 0) <= 0:
                        continue
                    samples = "、".join(map(str, row.get("sample_lines", [])))
                    self.log(f"字典：{path}；异常跳过 {row['skipped_lines']} 行；"
                             f"异常行号示例：{samples or '无'}。", "warning")
                self._snapshot["detail"] += "\n" + detail
                notice = self._snapshot["detail"]
            from .wordlist_summary import reference_encoding_notice
            reference_notice = reference_encoding_notice(result)
            if reference_notice:
                for line in reference_notice.splitlines():
                    self.log(line, "warning")
                self._snapshot["detail"] += "\n" + reference_notice.splitlines()[0]
                notice = "\n\n".join(part for part in (notice, reference_notice) if part)
            if result.get("recovery_note"):
                self.log(result["recovery_note"], "warning")
            if state == "completed" and result.get("duplicate_sources"):
                from .wordlist_summary import duplicate_source_notice
                duplicate_notice = duplicate_source_notice(result)
                notice = "\n\n".join(part for part in (notice, duplicate_notice) if part)
                for row in result["duplicate_sources"]:
                    self.log(f"未参与去重的重复字典：{row['path']}；重复于：{row['duplicate_of']}")
        self._worker = None
        if self.has_resume and not worker.error and (worker.result or (worker.cancelled and not worker.pause_requested)):
            try:
                self.set_preferences(dict(self.preferences, resume_dir=""))
            except (OSError, ValueError) as exc:
                self.log(f"清除恢复记录失败：{exc}；请检查配置目录权限。", "error")
        worker.deleteLater()
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()

        if (state == "completed" and self._snapshot.get("result") and self._snapshot["result"].get("files")
                and not self._shutting_down and not self.has_resume):
            self._owner.completion_action.start(self.preferences.get("after_action", "none"), source="wordlist")
        countdown = self._owner.completion_action
        has_duplicate_notice = state == "completed" and bool((worker.result or {}).get("duplicate_sources"))
        has_reference_notice = state == "completed" and (worker.result or {}).get("reference_skipped_lines", 0) > 0
        if notice and not self._shutting_down and (has_duplicate_notice or has_reference_notice or not (countdown.source == "wordlist" and countdown.deadline is not None)):
            self._owner.taskFinishedNotice.emit("字典处理完成", notice)

    def shutdown(self):
        """退出时禁止新任务并请求取消；所有者等待 activityChanged 后释放。"""
        self._shutting_down = True
        if self._directory_request is not None:
            self._directory_request.cancel()
        if self._worker is not None:
            if self.has_resume and not self._worker.discard_only and self._snapshot["state"] != "stopping":
                self.pause_async()
            else:
                self.stop_async()
