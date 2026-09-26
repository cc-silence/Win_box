"""跑包常驻服务：目标队列、快照回放与 worker 生命周期。"""

import hashlib
import logging
import os
import time
from dataclasses import asdict, replace
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, Signal, Slot

from modules.config_services.capture_settings_manager import CaptureSettingsManager

from .hashcat_runner import HashcatPlan, HashcatRunner
from .native_cpu_runner import NativeCpuRunner
from .models import CrackProgress, CrackSnapshot, CrackTarget, CrackTaskState, TargetGroup
from .background_job import CrackBackgroundJob
from .import_policy import ImportResult, network_identity, duplicate_signal_label, duplicate_import_report
from .target_groups import TargetGroupsMixin, FolderIntakeJob, unique_group_name, target_root_order, ordered_targets


from .history_delivery import HistoryDeliveryMixin


def resolve_legacy_passwords(snapshot, ids):
    """读取旧格式结果文件密码；只读冻结快照，无 IO 者直接跳过。

    调用方负责把返回值并入 _final_passwords 并从待读集合移除；
    读不到（文件缺失）也缓存空串，避免每次构建重复打开。
    """
    from .state_store import legacy_final_password
    resolved = {}
    if not ids:
        return resolved
    wanted = set(ids)
    for item in snapshot.targets:
        if item.target_id in wanted and item.result_file:
            resolved[item.target_id] = legacy_final_password(item.result_file)
    return resolved


def build_state_records(snapshot, passwords, encoded, legacy_ids=()):
    """由后台提交线程执行的记录序列化；只读冻结快照与传入副本。

    主线程不再逐次全量构建：N 个完成事件即产生 N 次 O(N) 构建，
    名单越大完成瞬间卡得越久。快照 dataclass 全部冻结不可变，可安全
    跨线程引用；passwords/encoded 为调用方传入的当次副本，后台只读。
    内容与 saved_targets_snapshot + 落盘密码合并保持一致。
    """
    portable_cache = {}

    def portable(value):
        text = str(value or "")
        if text not in portable_cache:
            portable_cache[text] = CaptureSettingsManager._portable_optional_path(text)
        return portable_cache[text]

    passwords = dict(passwords)
    resolved = resolve_legacy_passwords(snapshot, legacy_ids)
    passwords.update(resolved)
    records = [
        {
            "hash_file": portable(item.hash_file),
            "source": portable(item.source),
            "mode": str(item.mode or "22000"),
            "ssid": str(item.ssid or ""),
            "ssid_hex": item.ssid_hex,
            "bssid": str(item.bssid or ""),
            "status": str(item.status or "pending"),
            "note": str(item.note or ""),
            "result_file": portable(item.result_file),
            "selected": item.selected,
            "progress": asdict(replace(item.progress, guess="")),
            "elapsed_seconds": item.elapsed_seconds,
            "attempt": item.attempt,
            "found_dictionary": item.found_dictionary,
            "processed": item.processed,
            "target_id": item.target_id,
            "group_id": item.group_id,
            "completed_preset_ids": list(item.completed_preset_ids),
            "final_password": passwords.get(item.target_id, ""),
            "final_password_encoded": item.target_id in encoded,
        }
        for item in snapshot.targets
    ]
    groups = [asdict(group) for group in snapshot.groups]
    return (records, groups, target_root_order(snapshot.targets, snapshot.groups, snapshot.root_order),
            resolved)


class CrackService(QObject, TargetGroupsMixin, HistoryDeliveryMixin):
    """长期持有跑包目标与 hashcat 会话，页面只订阅快照。

    信号 snapshotChanged 回放 CrackSnapshot；messageGenerated 进跑包信息窗；
    settingsMessageGenerated 进跑包设置页右侧信息窗（探测、基准与设备消息）；
    passwordFound 携带 (目标显示名, 结果文件, 取密码钥匙)（绝不带密码，密码
    由页面经 take_found_password 一次性取走显示）；taskFinishedNotice 发终局
    弹窗文本。最终密码独立保存在名单状态文件，不进普通配置、日志与快照。
    """

    snapshotChanged = Signal(object)
    activityChanged = Signal()
    messageGenerated = Signal(str, str)
    settingsMessageGenerated = Signal(str, str)
    passwordFound = Signal(str, str, str)
    taskFinishedNotice = Signal(str, str)
    devicesChanged = Signal(object)
    targetsChanged = Signal()
    resultDirectoryRequested = Signal(str)
    importPrepared = Signal(object)
    importIdentitiesReady = Signal(object)
    importDirectoriesChanged = Signal(object)
    presetsCompleted = Signal()
    _completionSnapshotRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.snapshot = CrackSnapshot()
        self._worker = None
        self._found_passwords = {}
        self._final_passwords = {}
        self._legacy_password_pending = set()
        self._result_dir_opened_generation = None
        self._encoded_passwords = set()
        self._last_options = {}
        self._preferences = None
        self._preferences_provider = None
        self._task_generation = 0
        self._eta_stats = {}
        self._shutting_down = False
        self._write_failures = 0
        self._background_job = None
        self._completion_outbox = []
        self._completion_sequence = 0
        self._flushing_history = False
        self._history_delivery_error = ""
        self._state_store = None
        self._state_committer = None
        self._state_waiters = []
        self._pending_queue_done = None
        self._completion_snapshot_pending = False
        self._completionSnapshotRequested.connect(self._flush_completion_snapshot, Qt.QueuedConnection)
        self._persisted_targets = None
        self._persisted_target_records = ()
        self._state_error = ""
        self._state_warning = ""
        self._pending_import = None
        self._import_groups = ()
        self._import_membership = {}
        self._import_roots = ()
        self._deferred_imports = []
        self._resuming_imports = False
        self._cleanup_protected = ()
        from .queue_elapsed import QueueElapsed
        self._queue_elapsed_clock = QueueElapsed()
        self._target_started_at = 0.0
        self._compute_started_at = None
        self._compute_seconds = 0.0
        self._average_base = None
        self._speed_updated_at = None
        self._paused_at = None
        self._paused_seconds = 0.0
        self._recovering_progress = False
        from modules.cache_maintenance import CacheMaintenance
        self.cache_maintenance = CacheMaintenance(self)
        self.startup_maintenance = None
        self.cache_maintenance.activityChanged.connect(self._on_maintenance_activity)
        self.cache_maintenance.warning.connect(self.messageGenerated)
        from .wordlist_tools_service import WordlistToolsService
        self.wordlist_tools = WordlistToolsService(self)
        self.wordlist_tools.activityChanged.connect(self._on_auxiliary_activity)
        from .completion_action import CompletionAction
        self.completion_action = CompletionAction(self)
        from .dictionary_availability import DictionaryAvailability
        self.dictionary_availability = DictionaryAvailability(self)
        from .history_service import CrackHistoryService
        self.history = CrackHistoryService(self)

    def _on_auxiliary_activity(self):
        """文件工具活动使旧终局失效，并取消尚未执行的电源工作。"""
        self._task_generation += 1
        self.completion_action.cancel()
        if self._background_job is not None and self._background_job.kind == "power":
            self._background_job.cancel.set()
        self.activityChanged.emit()

    def _on_maintenance_activity(self):
        """维护槽也影响可编辑状态，结束后立即解除表格的旧禁用状态。"""
        if not self.maintenance_active:
            self._cleanup_protected = ()
        self._resume_deferred_imports()
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()

    def _resume_deferred_imports(self):
        """任务释放后继续已接收的导入；同步启动失败不递归调度。"""
        if self._resuming_imports:
            return
        self._resuming_imports = True
        try:
            while self._deferred_imports and not self.is_busy and not self._shutting_down:
                paths, settings, group_id = self._deferred_imports.pop(0)
                if self.prepare_import_async(paths, settings, group_id):
                    break
                self.messageGenerated.emit("排队导入未启动，请检查目标分组和当前错误信息后重新拖入。", "warning")
        finally:
            self._resuming_imports = False

    def configure_state(self, settings_manager):
        """绑定持久存储一次；页面释放后仍由服务保存，迁移旧名单。"""
        self.wordlist_tools.configure_store(settings_manager)
        self.history.configure(settings_manager)
        if self._state_store is not None:
            return
        from .state_store import CrackStateStore
        store = CrackStateStore(settings_manager)
        try:
            saved = store.load_state()
            if store.warning:
                self.messageGenerated.emit(store.warning, "warning")
            self.snapshot = replace(self.snapshot, root_order=tuple(saved["root_order"]),
                                    groups=tuple(TargetGroup(g["group_id"], g["name"], g.get("expanded", True)) for g in saved["groups"]))
            self._completion_outbox = list(saved.get("completion_outbox", []))
            self._completion_sequence = max(saved.get("completion_sequence", 0), self.history.sequence)
            self.set_saved_targets(saved["targets"])
            self._state_store = store
            self._persist_targets()
        except (OSError, ValueError) as exc:
            self._state_error = f"读取目标状态失败：{exc}。请检查状态文件与目录权限。"
            self.snapshot = replace(self.snapshot, last_error=self._state_error)

    def _persist_targets(self, recover=False, groups_only=False):
        """在发布结果前保存；失败会阻止后置动作并取消当前队列。"""
        if self._state_error and not recover:
            return False
        if self._state_store is None:
            return not self._state_error
        try:
            if (getattr(self._worker, "_thread", None) is not None
                    or self._state_committer is not None and self._state_committer.pending):
                if self._state_committer is None:
                    from .state_commit_queue import StateCommitQueue
                    self._state_committer = StateCommitQueue(self._state_store, self.history.store, self)
                    self._state_committer.completed.connect(self._on_state_committed)
                # 序列化移到后台线程：主线程只传冻结快照引用与小副本，
                # 避免 N 个完成事件各做一次 O(N) 构建卡住界面。
                from functools import partial
                self._state_committer.submit({
                    "build": partial(build_state_records, self.snapshot,
                                     dict(self._final_passwords), frozenset(self._encoded_passwords),
                                     frozenset(self._legacy_password_pending)),
                    "completion_outbox": list(self._completion_outbox),
                    "completion_sequence": self._completion_sequence})
                return True
            # 纯展开操作复用上次成功保存的记录；目标快照变化时必须重新序列化。
            # 仅空闲同步路径走到这里，跑包中的提交已在上面转后台。
            if groups_only and self.snapshot.targets is self._persisted_targets:
                records = self._persisted_target_records
            else:
                records = [dict(record, final_password=self._final_passwords.get(record["target_id"], ""),
                                final_password_encoded=record["target_id"] in self._encoded_passwords)
                           for record in self.saved_targets_snapshot()]
                if self._legacy_password_pending:
                    # 空闲同步保存顺手补读尚未展示过的旧密码，之后永久不再重复打开。
                    resolved = resolve_legacy_passwords(self.snapshot, self._legacy_password_pending)
                    if resolved:
                        self._final_passwords.update(resolved)
                        self._legacy_password_pending.difference_update(resolved)
                        for record in records:
                            if record["target_id"] in resolved:
                                record["final_password"] = resolved[record["target_id"]]
            warning = self._state_store.save(records, [asdict(g) for g in self.snapshot.groups],
                                   target_root_order(self.snapshot.targets, self.snapshot.groups, self.snapshot.root_order),
                                   completion_outbox=self._completion_outbox,
                                   completion_sequence=self._completion_sequence)
            warning = warning if isinstance(warning, str) else ""
            if warning and warning != self._state_warning:
                self.messageGenerated.emit(warning, "warning")
            self._state_warning = warning
            self._persisted_targets = self.snapshot.targets
            self._persisted_target_records = records
            if recover:
                if self.snapshot.last_error == self._state_error:
                    self.snapshot = replace(self.snapshot, last_error="")
                self._state_error = ""
            self._flush_history_completions()
            return True
        except (OSError, ValueError) as exc:
            if groups_only:
                self.messageGenerated.emit(
                    f"分组展开状态未保存：{str(exc).rstrip('。')}\n已恢复原展开状态，信号及结果不变，不影响当前跑包。", "warning")
                return False
            self._state_error = f"保存目标状态失败：{str(exc).rstrip('。')}。上次成功状态和已写入的结果文件保留；请处理文件错误后重新开始。"
            self.snapshot = replace(self.snapshot, last_error=self._state_error)
            if self._worker is not None:
                self.snapshot = replace(self.snapshot, task_state=CrackTaskState.STOPPING.value)
                self._worker.runner_request_stop()
            self.messageGenerated.emit(self._state_error, "error")
            return False

    def _after_state_commit(self, callback):
        if self._state_committer is not None and self._state_committer.pending:
            self._state_waiters.append((self._state_committer.serial, callback))
        elif not self._state_error:
            callback()

    def _publish_completion_snapshot(self):
        if self._state_committer is None:
            self.snapshotChanged.emit(self.snapshot)
        elif not self._completion_snapshot_pending:
            # Batch terminal events already queued in this event-loop turn.
            self._completion_snapshot_pending = True
            self._completionSnapshotRequested.emit()

    def _flush_completion_snapshot(self):
        self._completion_snapshot_pending = False
        self.snapshotChanged.emit(self.snapshot)

    def _on_state_committed(self, serial, result):
        error = result.get("error")
        if error:
            self._state_error = f"保存目标状态失败：{error}。上次成功状态和结果文件保留，请检查磁盘及目录权限。"
            self.snapshot = replace(self.snapshot, last_error=self._state_error)
            if self._worker is not None:
                self.snapshot = replace(self.snapshot, task_state=CrackTaskState.STOPPING.value)
                self._worker.runner_request_stop()
            self.messageGenerated.emit(self._state_error, "error")
        warning = result.get("warning", "")
        if warning and warning != self._state_warning:
            self.messageGenerated.emit(warning, "warning")
        self._state_warning = warning
        if result.get("history") is not None:
            self.history.accept_committed(result["history"], result["history_revision"])
        resolved = result.get("legacy_passwords") or {}
        if resolved:
            self._final_passwords.update(resolved)
            self._legacy_password_pending.difference_update(resolved)
        delivered = result.get("delivered", 0)
        self._completion_outbox = [entry for entry in self._completion_outbox if entry["sequence"] > delivered]
        history_error = result.get("history_error", "")
        if history_error:
            self._write_failures += 1
            if history_error != self._history_delivery_error:
                self.messageGenerated.emit(
                    f"跑包记录暂未写入：{history_error}。待补录信息已保存，重启后自动补录；请检查磁盘和目录权限。", "error")
        self._history_delivery_error = history_error
        ready = [callback for ticket, callback in self._state_waiters if ticket <= serial]
        self._state_waiters = [(ticket, callback) for ticket, callback in self._state_waiters if ticket > serial]
        if not self._state_error:
            for callback in ready:
                callback()
        if not self._state_committer.pending:
            self._persisted_targets = None
            self._persisted_target_records = ()
            payload, self._pending_queue_done = self._pending_queue_done, None
            if payload is not None:
                self._on_queue_done(payload)
            self.activityChanged.emit()

    @property
    def is_busy(self):
        """返回是否有跑包任务占用 hashcat。"""

        return self.maintenance_active or self._worker is not None or self._background_job is not None or (
            self._state_committer is not None and self._state_committer.pending) or self.snapshot.task_state in {
            CrackTaskState.STARTING.value,
            CrackTaskState.RUNNING.value,
            CrackTaskState.PAUSED.value,
            CrackTaskState.STOPPING.value,
        }

    @property
    def maintenance_active(self):
        """仅服务内维护（删除目标等）阻塞冲突操作；全局启动清理不阻塞页面。"""
        return self.cache_maintenance.active

    @property
    def target_cleanup_only(self):
        """只清理已删除目标时允许继续删除；新执行仍等清理队列结束。"""
        return (self.cache_maintenance.active and not self._shutting_down and not self._worker
                and not self._background_job and self._pending_import is None
                and self.snapshot.task_state in {"idle", "failed"}
                and not self.wordlist_tools.has_running_task)

    @property
    def has_activity(self):
        """聚合独立任务槽，仅供常驻生命周期与退出等待使用。"""
        return (self.is_busy or self.wordlist_tools.is_busy
                or self.wordlist_tools.directory_open_active)

    def work_dir(self):
        """返回软件根目录下的跑包工作目录；不可写时降级到系统临时目录。"""

        from modules.config_manager import CRACK_WORK_DIR
        import tempfile
        try:
            CRACK_WORK_DIR.mkdir(parents=True, exist_ok=True)
            return CRACK_WORK_DIR
        except OSError as exc:
            fallback = Path(tempfile.gettempdir()) / "CrackTool-crack-work"
            try:
                fallback.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise OSError(f"无法创建工作目录：{CRACK_WORK_DIR}；原因：{exc}。请确认软件目录可写、磁盘空间充足。") from exc
            try:
                self.messageGenerated.emit(
                    f"软件目录不可写，已临时使用系统目录：{fallback}；原因：{exc}。", "warning")
            except Exception:
                pass
            return fallback

    @staticmethod
    def resolve_exe(exe):
        """把便携路径解析为真实 hashcat 路径；解析失败返回空串。"""

        text = str(exe or "").strip()
        if not text:
            return ""
        try:
            resolved = CaptureSettingsManager.resolve_path(text)
        except (OSError, ValueError):
            return ""
        return str(resolved)

    # ---------------- 目标导入 ----------------

    def update_preferences(self, settings):
        """主线程同步最新普通偏好；运行参数仍冻结，待执行电源动作可取消。"""
        self._preferences = dict(settings or {})
        if self._worker is not None:
            rest = CaptureSettingsManager.normalize_rest_settings(self._preferences)
            self._worker.rest_schedule.update_settings(
                rest["rest_enabled"], rest["rest_interval_minutes"], rest["rest_duration_minutes"])
        if self.completion_action.source == "crack":
            self.completion_action.preferences_changed(self._preferences.get("after_action", "none"))
        job = self._background_job
        if (job is not None and job.kind == "power" and getattr(job, "power_source", "crack") == "crack"
                and job.arguments != (self._preferences.get("after_action", "none"),)):
            job.cancel.set()

    def set_preferences_provider(self, provider=None):
        """绑定主线程内存配置读取器；页面释放前清除，最后偏好由服务保留。"""
        self._preferences_provider = provider

    def _current_preferences(self):
        """仅在服务主线程读取实时配置，不从后台访问页面或重读磁盘。"""
        if self._preferences_provider is not None:
            self.update_preferences(self._preferences_provider())
        return dict(self._last_options if self._preferences is None else self._preferences)

    def _password_notice_enabled(self):
        """Read the live notification preference without changing directory behavior."""
        return CaptureSettingsManager._bool(self._current_preferences().get("notify_on_cracked"), True)

    def prepare_import_async(self, paths, settings, group_id=""):
        """文件按钮与拖放共用后台准备；确认期间继续持有导入任务槽。"""
        if self.history.error:
            self.messageGenerated.emit(self.history.error, "error")
            return False
        paths = tuple(paths)
        if not paths:
            return False
        if self.target_cleanup_only and not self._state_error:
            self._deferred_imports.append((tuple(paths), dict(settings or {}), group_id))
            self.messageGenerated.emit("导入已排队，后台清理完成后会自动开始，无需再次拖入。", "info")
            return True
        if self.is_busy or self._shutting_down:
            self.messageGenerated.emit("导入未开始：当前任务或清理尚未结束，或程序正在退出，请稍后重试。", "warning")
            return False
        if self._state_error:
            if self._state_store is None:
                self.messageGenerated.emit(self._state_error, "error")
                return False
            if not self._persist_targets(recover=True):
                return False
        if group_id and group_id not in {g.group_id for g in self.snapshot.groups}:
            self.messageGenerated.emit("导入未开始：目标分组已不存在，请重新选择分组。", "warning")
            return False
        self._pending_import = dict(settings or {})
        self._import_roots = tuple(paths)
        return self._start_background("intake", (self._import_roots, group_id))

    def finish_import_preparation(self, prepared, ssid_map=None, accepted=True, unverified_paths=()):
        """确认返回后复核准备结果身份；取消不创建分组。"""
        if prepared is not self._pending_import:
            return False
        self._pending_import = None
        cancelled = not accepted or self._shutting_down or self.snapshot.task_state == "stopping"
        self.snapshot = replace(self.snapshot, task_state="idle", progress=CrackProgress())
        if cancelled:
            self._resume_deferred_imports()
            self.snapshotChanged.emit(self.snapshot)
            self.activityChanged.emit()
            return False
        entries, folders, suggestions, notes, _diagnostics, settings = prepared
        from .capture_import_warning import CaptureImportWarning
        unverified = {p: _diagnostics[p] for p, _g in entries
                      if p in unverified_paths and isinstance(_diagnostics.get(p), CaptureImportWarning)}
        entries = [(p, g) for p, g in entries if not isinstance(_diagnostics.get(p), CaptureImportWarning)
                   or p in unverified]
        groups = list(self.snapshot.groups)
        for group in folders:
            groups.append(replace(group, name=unique_group_name(group.name, groups)))
        self._import_groups = tuple(groups[len(self.snapshot.groups):])
        self._import_membership = dict(entries)
        suggestions = dict(suggestions, **dict(ssid_map or {}))
        for note in notes:
            self.messageGenerated.emit(note, "warning")
        return self.import_files_async([p for p, _g in entries], settings, suggestions,
                                       unverified_captures=unverified)

    def import_files_async(self, paths, settings, ssid_map=None, group_id="", unverified_captures=None):
        """后台校验导入并追加到队列；界面不阻塞，主线程不碰文件解析。"""

        if self._shutting_down or self.is_busy or self._state_error or self.history.error:
            return False
        if group_id and group_id not in {g.group_id for g in self.snapshot.groups}:
            return False
        paths = tuple(paths)
        work = self.work_dir() / f"import-{uuid4().hex}"
        options = dict(settings or {})
        if not self._import_membership and not self._import_groups:
            self._import_membership = {str(Path(p)): group_id for p in paths}
        return self._start_background("import", (tuple(paths), work, options.get("output_dir", ""),
                                                  dict(ssid_map or {}), self.snapshot.targets,
                                                  dict(unverified_captures or {}), self.history.identities))

    def remove_targets(self, indexes):
        """提交稳定目标删除后后台清理自有缓存，原始来源与结果文件保留。"""

        if self.is_busy and not self.target_cleanup_only:
            self.messageGenerated.emit("队列运行期间不能删除目标，请先停止。", "warning")
            return 0
        kept = [item for item in self.snapshot.targets if item.target_id not in set(indexes)]
        removed = len(self.snapshot.targets) - len(kept)
        return removed if self._commit_structure(targets=kept, allow_busy=self.target_cleanup_only) else 0

    def clear_targets(self):
        """清空未开始的目标，保留正在跑的；返回清掉条数，主线程调用。"""

        return self.remove_targets([
            item.target_id for item in self.snapshot.targets
            if item.status != "running"
        ])

    # ---------------- 设备探测 ----------------

    def probe_devices_async(self, exe, settings=None):
        """后台探测 hashcat 版本与设备，结果进 devicesChanged 与信息窗。"""

        if self._shutting_down or self.is_busy:
            return False
        if (settings or {}).get("compute_mode") == "cpu":
            return self._start_background("probe", ("", "cpu", (settings or {}).get("cpu_threads", 0)))
        resolved = self.resolve_exe(exe)
        if not resolved:
            self.settingsMessageGenerated.emit("hashcat 路径为空，请先在跑包设置中选择 hashcat.exe。", "warning")
            return False

        return self._start_background("probe", (resolved, dict(settings or {})))

    def benchmark_async(self, exe, settings=None):
        """后台跑 hashcat 基准（-m 22000），结果进信息窗；耗时约半分钟。"""

        if self._shutting_down or self.is_busy:
            if self.is_busy:
                self.settingsMessageGenerated.emit("有跑包任务在跑，先取消再测基准。", "warning")
            return False
        if (settings or {}).get("compute_mode") == "cpu":
            return self._start_background("benchmark", ("", "cpu", (settings or {}).get("cpu_threads", 0)))
        resolved = self.resolve_exe(exe)
        if not resolved or not Path(resolved).is_file():
            self.settingsMessageGenerated.emit(
                f"hashcat 不存在：{resolved or '（空路径）'}，请在跑包设置中重选。", "warning")
            return False

        return self._start_background("benchmark", (resolved, dict(settings or {})))

    def _completion_preference(self, source="crack"):
        if source == "wordlist":
            return self.wordlist_tools.preferences.get("after_action", "none")
        return self._current_preferences().get("after_action", "none")

    def _start_background(self, kind, arguments, *, power_source="crack"):
        """登记互斥和取消句柄后启动，结果只在服务所属线程合并。"""
        if self._shutting_down or self.is_busy:
            return False
        job = FolderIntakeJob(kind, arguments) if kind == "intake" else CrackBackgroundJob(kind, arguments)
        if kind == "power":
            job.power_source = power_source
        job.completed.connect(self._on_background_done, Qt.QueuedConnection)
        self._background_job = job
        self._task_generation += 1
        self.snapshot = replace(self.snapshot, task_state="starting",
                                progress=CrackProgress(title={"intake": "正在准备导入", "import": "正在导入", "probe": "正在检测设备", "benchmark": "正在测试性能", "power": "正在执行电源动作"}[kind]))
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()
        try:
            if kind == "power":
                latest = self._completion_preference(power_source)
                if (latest != arguments[0] or self.wordlist_tools.is_busy
                        or self._shutting_down):
                    job.cancel.set()
            job.start()
        except Exception as exc:
            job.error = str(exc)
            self._on_background_done(job)
            return False
        return True

    @Slot(object)
    def _on_background_done(self, job):
        """结束辅助任务；失败、取消与退出均不发布迟到的成功结果。"""
        if job is not self._background_job:
            return
        if job.kind != "import":
            self._background_job = None
        cancelled = job.cancel.is_set() or self._shutting_down
        self.snapshot = replace(self.snapshot, task_state="failed" if job.error and not cancelled else "idle",
                                progress=CrackProgress(), last_error=job.error if not cancelled else "")
        # 探测与基准从设置页发起，结果进设置页右侧信息窗，不跑到跑包信息窗。
        settings_channel = self.settingsMessageGenerated if job.kind in {"probe", "benchmark"} else self.messageGenerated
        if not cancelled and job.error:
            settings_channel.emit(f"后台操作失败：{job.error}。请检查文件、权限与程序后重试。", "error")
        elif not cancelled and job.result is not None:
            if job.kind == "import":
                targets, notes = job.result
                self.importIdentitiesReady.emit((tuple(targets),
                    tuple(job.result.skipped_names) if isinstance(job.result, ImportResult) else ()))
                seen = set(self.history.identities)
                prior = {t.target_id: (t, identity) for t, identity in job.result.existing} if isinstance(job.result, ImportResult) else {}
                for target in self.snapshot.targets:
                    old, identity = prior.get(target.target_id, (None, None))
                    identity = identity if old == target else network_identity(target)
                    if identity is not None:
                        seen.add(identity)
                accepted = []
                skipped = job.result.skipped if isinstance(job.result, ImportResult) else 0
                current_duplicates = list(job.result.current_duplicate_names) if isinstance(job.result, ImportResult) else []
                history_duplicates = list(job.result.history_duplicate_names) if isinstance(job.result, ImportResult) else []
                ids = {t.target_id for t in self.snapshot.targets}
                for target in targets:
                    identity = network_identity(target)
                    if target.target_id in ids or (identity is not None and identity in seen):
                        skipped += 1
                        (history_duplicates if identity in self.history.identities else current_duplicates).append(
                            duplicate_signal_label(target))
                        continue
                    accepted.append(target)
                    ids.add(target.target_id)
                    if identity is not None:
                        seen.add(identity)
                targets = tuple(accepted)
                groups = list(self.snapshot.groups)
                group_ids = {g.group_id for g in groups}
                groups.extend(g for g in self._import_groups if g.group_id not in group_ids)
                membership = dict(self._import_membership)
                for source in dict.fromkeys(t.source for t in targets):
                    if not membership.get(source, "") and sum(t.source == source for t in targets) > 1:
                        group = TargetGroup(uuid4().hex, unique_group_name(Path(source).stem, groups))
                        groups.append(group)
                        membership[source] = group.group_id
                valid_groups = {g.group_id for g in groups}
                targets = tuple(replace(t, group_id=membership.get(t.source, "")
                                        if membership.get(t.source, "") in valid_groups else "") for t in targets)
                committed = True
                if targets or tuple(groups) != self.snapshot.groups:
                    committed = self._commit_structure(self.snapshot.targets + targets, groups, allow_busy=True)
                for note in notes:
                    self.messageGenerated.emit(note, "info")
                self.messageGenerated.emit(f"导入完成：实际新增 {len(targets) if committed else 0} 个信号，跳过 {skipped} 个重复信号。",
                                           ("success" if targets else "warning") if committed else "error")
                if committed and skipped:
                    report = duplicate_import_report(len(targets), current_duplicates, history_duplicates)
                    self.taskFinishedNotice.emit("导入完成", report)
                if isinstance(job.result, ImportResult):
                    self.messageGenerated.emit(f"文件汇总：成功 {len(job.result.successful_sources)}，失败 {len(job.result.failed_sources)}。",
                                               "warning" if job.result.failed_sources else "info")
                    if committed and job.result.successful_sources:
                        from modules.config_manager import make_portable_path
                        successful = {Path(p) for p in job.result.successful_sources}
                        directories = {}
                        for raw in self._import_roots:
                            root = Path(raw)
                            if root in successful:
                                directories["import_dir"] = make_portable_path(root.parent)
                            elif any(root in path.parents for path in successful):
                                directories["import_folder_dir"] = make_portable_path(root)
                        if directories:
                            self.importDirectoriesChanged.emit(directories)
            elif job.kind == "intake":
                self._pending_import = (*job.result, self._pending_import)
                self.snapshot = replace(self.snapshot, task_state="starting", progress=CrackProgress(title="等待导入确认"))
                self.snapshotChanged.emit(self.snapshot)
                self.importPrepared.emit(self._pending_import)
            elif job.kind == "probe":
                version, devices, warnings = job.result
                settings = job.arguments[1] if len(job.arguments) > 1 and isinstance(job.arguments[1], dict) else {}
                self.snapshot = replace(self.snapshot, devices=tuple(devices), hashcat_version=version,
                    gpu_requested_cuda=CaptureSettingsManager._bool(settings.get("use_cuda"), False))
                self.devicesChanged.emit(tuple(devices))
                if version:
                    settings_channel.emit(f"hashcat {version}，检测到 {len(devices)} 个计算设备。", "success" if devices else "warning")
                    for position, device in enumerate(tuple(devices), 1):
                        kind = "GPU" if device.kind == "gpu" else "CPU" if device.kind == "cpu" else "未知设备"
                        memory = (f"，显存约 {device.memory_mb / 1024:.1f} GB" if device.memory_mb >= 1024
                                  else f"，显存约 {device.memory_mb:.0f} MB" if device.memory_mb > 0 else "")
                        settings_channel.emit(
                            f"{kind}{position}：{device.name or '未知名称'}（{device.backend or '未知后端'}{memory}）。", "info")
                for warning in warnings:
                    settings_channel.emit(warning, "warning")
            elif job.kind == "power":
                self.messageGenerated.emit(str(job.result), "info")
            else:
                from .progress_metrics import benchmark_summary
                code, text = job.result
                speeds = benchmark_summary(text)
                settings_channel.emit(
                    "性能测试：" + speeds if code == 0 and speeds else f"基准测试未成功（退出码 {code}），请检查设备运行时。",
                    "success" if code == 0 and speeds else "error")
                settings_channel.emit("原始诊断：\n" + text, "info")
        if job.kind == "import":
            if isinstance(job.result, ImportResult):
                retained = self.snapshot.targets
                self.cache_maintenance.start(lambda cancel: job.result.cleanup(retained, cancel))
            self._import_groups = ()
            self._import_membership = {}
            self._background_job = None
        if job.kind == "intake" and (cancelled or job.error):
            self._pending_import = None
        self._resume_deferred_imports()
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()

    # ---------------- 跑包任务 ----------------

    def start_async(self, settings, target_ids=None):
        """按配置启动队列跑包；每种拒绝都播报具体缺什么，不说空话。"""

        if self._shutting_down:
            return False
        if self.is_busy or self._worker is not None:
            running = sum(1 for item in self.snapshot.targets if item.status == "running")
            self.messageGenerated.emit(
                f"已有跑包任务在跑（{running} 个目标进行中），先取消再开新的。", "warning")
            return False
        if self._state_error:
            if self._state_store is None:
                self.messageGenerated.emit(self._state_error, "error")
                return False
            if not self._persist_targets(recover=True):
                return False
        from copy import deepcopy
        options = deepcopy(settings or {})
        options.update(CaptureSettingsManager.normalize_gpu_settings(options))
        options.update(CaptureSettingsManager.normalize_dictionary_presets(options))
        options["try_ssid_password"] = CaptureSettingsManager._bool(options.get("try_ssid_password"), True)
        options["preset_sequential"] = CaptureSettingsManager._bool(options.get("preset_sequential"), True)
        options["gpu_dictionary_batch"] = CaptureSettingsManager._bool(
            options.get("gpu_dictionary_batch"), CaptureSettingsManager.DEFAULTS["crack"]["gpu_dictionary_batch"])
        self.update_preferences(options)
        cpu_only = options.get("compute_mode") == "cpu"
        exe = self.resolve_exe(options.get("hashcat_path", ""))
        if not cpu_only and not exe:
            self.messageGenerated.emit("hashcat 路径为空，请先在跑包设置中选择 hashcat.exe。", "warning")
            return False
        if not cpu_only and not Path(exe).is_file():
            self.messageGenerated.emit(f"hashcat 不存在：{exe}，请在跑包设置中重选。", "error")
            return False
        wanted = set(target_ids) if target_ids is not None else {t.target_id for t in self.snapshot.targets if t.selected}
        if not wanted:
            self.messageGenerated.emit("没有勾选目标，请先勾选需要跑包的目标。", "warning")
            return False
        pending = [i for i, t in enumerate(self.snapshot.targets) if t.target_id in wanted and t.status in {"pending", "failed", "interrupted", "exhausted", "waiting"}]
        if not pending:
            states = {item.status for item in self.snapshot.targets}
            hint = "目标都已跑完，用右键“重新跑选中”可再跑。" if states else "请先点“导入握手包”。"
            self.messageGenerated.emit(f"没有待跑目标。{hint}", "warning")
            return False
        selected_presets = set(options["selected_dictionary_presets"])
        from .ssid_candidate import candidate_for_target
        name_targets = (self.snapshot.targets if options["gpu_dictionary_batch"] and not cpu_only
                        else (self.snapshot.targets[i] for i in pending))
        has_name = options["try_ssid_password"] and any(candidate_for_target(target) for target in name_targets)
        if not selected_presets and not str(options.get("mask", "") or "").strip() and not has_name:
            self.messageGenerated.emit("没有勾选字典预设，请在跑包侧栏至少勾选一个预设。", "warning")
            return False
        if selected_presets and not any(
                selected_presets - set(self.snapshot.targets[i].completed_preset_ids or ()) for i in pending):
            self.presetsCompleted.emit()
            self.messageGenerated.emit("已勾选的预设均已跑完，跳过跑包。", "info")
            return False
        dictionaries = [entry for preset in options["dictionary_presets"] if preset["id"] in selected_presets
                        for entry in preset["dictionaries"] if entry["enabled"]]
        mask = str(options.get("mask", "") or "").strip()
        if cpu_only and mask:
            self.messageGenerated.emit("本机 CPU 后端暂不支持掩码，请清空掩码使用字典，或选择 GPU。", "warning")
            return False
        if not dictionaries and not mask and not has_name:
            self.messageGenerated.emit("没有启用字典、掩码或可用的信号名称候选，请添加字典或检查名称。", "warning")
            return False
        self._write_failures = 0
        self._queue_elapsed_clock.start()
        self.snapshot = replace(
            self.snapshot,
            task_state=CrackTaskState.STARTING.value,
            progress=CrackProgress("准备跑包", 0, 0, "正在启动本机 CPU 后端。" if cpu_only else "正在启动 hashcat。", True),
            last_error="",
            started_at=time.monotonic(),
            current_index=-1,
        )
        worker = _CrackQueueWorker(
            self, exe, tuple(pending), tuple(dictionaries), mask, options,
        )
        worker.progress.connect(self._on_progress)
        worker.message.connect(self.messageGenerated)
        worker.targetStarted.connect(self._on_target_started)
        worker.targetDone.connect(self._on_target_done)
        worker.queueDone.connect(self._on_queue_done)
        self._worker = worker
        self.dictionary_availability.clear()
        self._task_generation += 1
        # 先登记取消句柄，再发布 STARTING，订阅者可立即停止。
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()
        try:
            worker.start()
        except Exception as exc:
            logging.getLogger(__name__).exception("Crack queue thread start failed")
            self._on_queue_done({"failed": 1, "error": f"队列启动失败：{exc}"})
            return False
        return True

    def set_paused(self, paused):
        """乐观响应：请求成功即切界面状态并冻结进度，引擎确认后幂等对齐。"""
        worker = self._worker
        if worker is None or self.snapshot.task_state not in {"running", "paused"}:
            return False
        desired = bool(paused)
        if (self.snapshot.task_state == "paused") == desired:
            return True
        if not worker.runner_request_pause(desired):
            self.messageGenerated.emit("当前引擎尚不能接收暂停/继续请求，请等待状态更新。", "warning")
            return False
        now = time.monotonic()
        self._queue_elapsed_clock.set_paused(desired, now)
        if desired and self._paused_at is None:
            self._compute_seconds = self.target_elapsed(now)
            self._compute_started_at = None
            self._paused_at = now
        elif not desired and self._paused_at is not None:
            self._paused_seconds += max(0, now - self._paused_at)
            self._paused_at = None
            if self.snapshot.progress.phase_id == "compute" or self.snapshot.progress.phase_id.endswith(":compute"):
                self._compute_started_at = now
        self.snapshot = replace(self.snapshot, task_state="paused" if desired else "running")
        self.snapshotChanged.emit(self.snapshot)
        self.messageGenerated.emit("已暂停，进度已冻结；后台正在保存安全点。" if desired else "已继续，后台按保存点接续。", "info")
        return True

    def stop_async(self):
        """请求停止并保留检查点；执行器负责检查点退出及有界清理。"""

        countdown_cancelled = self.completion_action.cancel()
        if self._pending_import is not None and self._background_job is None:
            return self.finish_import_preparation(self._pending_import, accepted=False)
        if self._background_job is not None:
            self._background_job.cancel.set()
            self.snapshot = replace(self.snapshot, task_state="stopping")
            self.snapshotChanged.emit(self.snapshot)
            return True
        worker = self._worker
        if worker is None or not self.is_busy:
            return countdown_cancelled
        self.snapshot = replace(
            self.snapshot,
            task_state=CrackTaskState.STOPPING.value,
            progress=replace(self.snapshot.progress, title="正在停止"),
        )
        worker.runner_request_stop()
        self.snapshotChanged.emit(self.snapshot)
        self.messageGenerated.emit("正在停止计算；已有检查点将保留，是否可续跑以实际文件为准。", "info")
        return True

    def take_found_password(self, source):
        """一次性领取弹窗通知，不删除名单独立保存的最终密码。"""

        password = self._found_passwords.pop(str(source or ""), "")
        worker = self._worker
        if password and worker is not None and any(target.hash_file == source for target in worker._targets):
            # 页面领取后立即进入结果弹窗；须在嵌套事件循环处理 queueDone 前登记。
            worker._password_result_taken = True
        return password

    def password_for_display(self, target):
        """取独立名单密码；旧结果仅在尚未迁移时读取一次。"""

        if target is None:
            return ""
        if target.target_id not in self._final_passwords:
            if not any(item.target_id == target.target_id for item in self.snapshot.targets):
                return ""
            from .state_store import legacy_final_password
            self._final_passwords[target.target_id] = legacy_final_password(target.result_file)
            self._legacy_password_pending.discard(target.target_id)
            if self._final_passwords[target.target_id]:
                self._persist_targets()
        return self._final_passwords[target.target_id]

    def saved_targets_snapshot(self):
        """返回可落盘的目标列表（含状态与结果文件，不含密码）。"""

        return [
            {
                "hash_file": CaptureSettingsManager._portable_optional_path(item.hash_file),
                "source": CaptureSettingsManager._portable_optional_path(item.source),
                "mode": str(item.mode or "22000"),
                "ssid": str(item.ssid or ""),
                "ssid_hex": item.ssid_hex,
                "bssid": str(item.bssid or ""),
                "status": str(item.status or "pending"),
                "note": str(item.note or ""),
                "result_file": CaptureSettingsManager._portable_optional_path(item.result_file),
                "selected": item.selected,
                "progress": asdict(replace(item.progress, guess="")),
                "elapsed_seconds": item.elapsed_seconds,
                "attempt": item.attempt,
                "found_dictionary": item.found_dictionary,
                "processed": item.processed,
                "target_id": item.target_id,
                "group_id": item.group_id,
                "completed_preset_ids": list(item.completed_preset_ids),
            }
            for item in self.snapshot.targets
        ]

    def set_saved_targets(self, saved):
        """恢复名单；确实处理过的中断目标保留未跑完及原尝试身份。"""

        if self.is_busy or self.snapshot.targets:
            return
        items = []
        if isinstance(saved, list):
            for entry in saved:
                if not isinstance(entry, dict):
                    continue
                hash_file = str(entry.get("hash_file", "") or "")
                if not hash_file:
                    continue
                hash_file = str(CaptureSettingsManager.resolve_path(hash_file))
                from .state_store import progress_from_record
                status = str(entry.get("status", "pending") or "pending")
                processed = CaptureSettingsManager._bool(entry.get("processed"), False)
                if status in {"running", "paused"}:
                    status = "interrupted" if processed else "pending"
                degraded = False
                if processed and hash_file and not Path(hash_file).is_file():
                    # 冰点还原或手动删除导致恢复依赖缺失：放弃运行现场，保留目标与结果。
                    status = "interrupted"
                    degraded = True
                items.append(CrackTarget(
                    hash_file=hash_file,
                    source=str(CaptureSettingsManager.resolve_path(entry["source"])) if entry.get("source") else "",
                    mode=str(entry.get("mode", "22000") or "22000"),
                    ssid=str(entry.get("ssid", "") or ""),
                    ssid_hex=str(entry.get("ssid_hex", "") or ""),
                    bssid=str(entry.get("bssid", "") or ""),
                    status=status if status in {"pending", "failed", "exhausted", "cracked", "interrupted"} else "pending",
                    note=("恢复文件不完整，已放弃失效运行现场；目标和结果已保留，可重新开始。" if degraded
                          else str(entry.get("note", "") or "")),
                    result_file=str(CaptureSettingsManager.resolve_path(entry["result_file"])) if entry.get("result_file") else "",
                    selected=CaptureSettingsManager._bool(entry.get("selected"), False),
                    progress=progress_from_record(entry.get("progress")),
                    elapsed_seconds=CaptureSettingsManager._clamp_float(entry.get("elapsed_seconds", 0), 0, 315360000, 0),
                    attempt=CaptureSettingsManager._clamp_int(entry.get("attempt", 0), 0, 2147483647, 0),
                    found_dictionary=str(entry.get("found_dictionary", "") or "")[:2048],
                    processed=processed,
                    target_id=str(entry.get("target_id") or uuid4().hex),
                    group_id=str(entry.get("group_id") or ""),
                    completed_preset_ids=tuple(entry.get("completed_preset_ids", ())),
                ))
                if "final_password" in entry:
                    self._final_passwords[items[-1].target_id] = entry["final_password"]
                elif items[-1].result_file:
                    # 旧格式状态文件：密码文件读取推迟到首次展示或落盘时，
                    # 启动不再逐个打开文件。
                    self._legacy_password_pending.add(items[-1].target_id)
                if entry.get("final_password_encoded") is True:
                    self._encoded_passwords.add(items[-1].target_id)
        if items:
            roots = target_root_order(items, self.snapshot.groups, self.snapshot.root_order)
            self.snapshot = replace(self.snapshot, root_order=roots,
                                    targets=ordered_targets(items, self.snapshot.groups, roots))
            self.snapshotChanged.emit(self.snapshot)
            if any("恢复文件不完整" in t.note for t in self.snapshot.targets):
                try:
                    self.messageGenerated.emit(
                        "检测到上次任务的恢复文件不完整，已放弃失效运行现场；已保留目标和结果，可重新开始。", "warning")
                except Exception:
                    pass

    def reset_targets(self, indexes):
        """仅清除显示状态；已跑出保留密码与结果，需用移除已跑出清理。"""

        if self.is_busy:
            return
        wanted = set(indexes or ())
        targets = [
            replace(item, status="pending", note="待跑。")
            if item.target_id in wanted and item.status != "cracked" else item
            for index, item in enumerate(self.snapshot.targets)
        ]
        return self._commit_structure(targets=targets)

    def clear_preset_history(self, identities):
        """显式清历史才开启新尝试，旧会话文件保留但不再作为跳过证据。"""
        if self.is_busy:
            return False
        wanted = set(identities)
        changed = self._commit_structure(targets=tuple(
            replace(t, completed_preset_ids=(), attempt=t.attempt + 1, progress=CrackProgress(),
                    elapsed_seconds=0, processed=False) if t.target_id in wanted else t
            for t in self.snapshot.targets))
        if changed:
            import os
            paths = {os.path.normcase(str(Path(t.hash_file).resolve())) for t in self.snapshot.targets
                     if t.target_id in wanted}
            self._eta_stats = {key: value for key, value in self._eta_stats.items()
                               if key[0][0] not in paths}
        return changed

    def set_target_selected(self, target_id, selected):
        """按目标 ID 修改勾选，运行中冻结目标选择。"""

        if self.is_busy:
            return
        return self._commit_structure(targets=tuple(
            replace(item, selected=bool(selected) and item.status != "cracked") if item.target_id == target_id else item
            for item in self.snapshot.targets))

    def clear_finished(self, status):
        """只移除明确指定终态的目标，返回条数。"""

        if self.is_busy or status not in {"cracked", "exhausted"}:
            return 0
        kept = [item for item in self.snapshot.targets if item.status != status]
        removed = len(self.snapshot.targets) - len(kept)
        return removed if self._commit_structure(targets=kept) else 0

    # ---------------- worker 回调（主线程） ----------------

    def _on_progress(self, payload):
        if "batch_ids" in payload and set(payload["batch_ids"]) != set(self.snapshot.batch_target_ids):
            return
        if payload.get("event") == "batch_started":
            ids = tuple(payload["target_ids"])
            self._batch_elapsed_base = {t.target_id: t.elapsed_seconds for t in self.snapshot.targets if t.target_id in ids}
            self._on_target_started(ids[0])
            progress = replace(self.snapshot.progress, job_index=payload.get("job_index", 0),
                               job_total=payload.get("job_total", 0))
            self.snapshot = replace(self.snapshot, batch_target_ids=ids, progress=progress, targets=tuple(
                replace(t, status="running", progress=progress) if t.target_id in ids else t
                for t in self.snapshot.targets))
            self._persist_targets()
            self.snapshotChanged.emit(self.snapshot)
            return
        if payload.get("event") == "batch_finished":
            ids = self.snapshot.batch_target_ids
            self.snapshot = replace(self.snapshot, batch_target_ids=(), targets=tuple(
                replace(t, status="waiting", progress=CrackProgress(title=payload.get("wait_title", "等待下一字典")),
                        elapsed_seconds=getattr(self, "_batch_elapsed_base", {}).get(t.target_id, 0) + self.target_elapsed())
                if t.target_id in ids and t.status in {"running", "interrupted"} else t for t in self.snapshot.targets))
            self.snapshotChanged.emit(self.snapshot)
            return
        if payload.get("event") == "rest_status":
            self.snapshot = replace(self.snapshot, rest_status=str(payload.get("text", "")),
                                    rest_can_hold=bool(payload.get("can_hold")))
            self.snapshotChanged.emit(self.snapshot)
            return
        if payload.get("event") == "preset_completed":
            wanted = payload["target_id"]
            self.snapshot = replace(self.snapshot, targets=tuple(
                replace(t, completed_preset_ids=tuple(dict.fromkeys((*t.completed_preset_ids, *payload["ids"]))))
                if t.target_id == wanted else t for t in self.snapshot.targets))
            self._persist_targets()
            self.snapshotChanged.emit(self.snapshot)
            return
        if payload.get("event") == "round_waiting":
            wanted = payload["target_id"]
            self.snapshot = replace(self.snapshot, targets=tuple(
                replace(t, status="waiting", progress=CrackProgress(title="等待下一轮预设"))
                if t.target_id == wanted else t for t in self.snapshot.targets))
            self.snapshotChanged.emit(self.snapshot)
            return
        if payload.get("event") == "eta":
            payload = {key: payload[key] for key in ("target_eta", "detail") if key in payload}
        snapshot = self.snapshot
        if payload.get("cache_directory"):
            self.messageGenerated.emit(f"字典实际缓存目录：{payload['cache_directory']}", "info")
            return
        if snapshot.task_state in {"starting", "running", "paused"} and "paused" in payload:
            paused = bool(payload["paused"])
            now = float(payload.get("active_at", time.monotonic()))
            self._queue_elapsed_clock.set_paused(paused, now)
            if paused and self._paused_at is None:
                self._compute_seconds = self.target_elapsed(now)
                self._compute_started_at = None
                self._paused_at = now
            elif not paused and self._paused_at is not None:
                self._paused_seconds += max(0, now - self._paused_at)
                self._paused_at = None
                if snapshot.progress.phase_id == "compute" or snapshot.progress.phase_id.endswith(":compute"):
                    self._compute_started_at = now
            targets = tuple(replace(target, status="interrupted" if paused and target.processed else "running",
                                    elapsed_seconds=self.target_elapsed(now) +
                                    (getattr(self, "_batch_elapsed_base", {}).get(target.target_id, 0) if snapshot.batch_target_ids else 0))
                            if (target.target_id in snapshot.batch_target_ids and target.status not in {"cracked", "exhausted", "failed"})
                            or (not snapshot.batch_target_ids and index == snapshot.current_index)
                            else target for index, target in enumerate(snapshot.targets))
            self.snapshot = replace(snapshot, task_state="paused" if paused else "running", targets=targets)
            self._persist_targets()
            self.snapshotChanged.emit(self.snapshot)
            return
        if payload.get("pause_error") and snapshot.task_state in {"running", "paused"}:
            self.messageGenerated.emit(str(payload["pause_error"]), "warning")
            return
        if snapshot.task_state in {CrackTaskState.IDLE.value, CrackTaskState.FAILED.value,
                                   CrackTaskState.STOPPING.value, CrackTaskState.PAUSED.value}:
            return
        if snapshot.task_state == CrackTaskState.STARTING.value:
            snapshot = replace(snapshot, task_state=CrackTaskState.RUNNING.value)
        now = time.monotonic()
        previous = snapshot.progress
        if payload.get("event") == "retry":
            self._recovering_progress = True
        phase = str(payload.get("phase_id") or previous.phase_id)
        if phase == "compute" or phase.endswith(":compute"):
            if self._compute_started_at is None:
                self._compute_started_at = now
        elif self._compute_started_at is not None:
            self._compute_seconds = self.target_elapsed(now)
            self._compute_started_at = None
        job_index = int(payload.get("job_index", previous.job_index) or 0)
        changed = phase != previous.phase_id or job_index != previous.job_index
        progress = CrackProgress() if changed and not self._recovering_progress else previous
        if changed:
            self._average_base = None
            self._speed_updated_at = None
        updates = {key: value for key, value in payload.items()
                   if key in CrackProgress.__dataclass_fields__ and value not in (None, "")}
        if self._recovering_progress:
            if phase.endswith(":compute") and int(payload.get("total", 0) or 0) > 0 and "current" in payload:
                self._recovering_progress = False
            else:
                # 恢复准备沿用最后计算进度，直到新进程报告实际检查点计数。
                for key in ("current", "total", "indeterminate", "counter_unit", "average_speed"):
                    updates.pop(key, None)
                updates["title"] = str(payload.get("title", "")) if payload.get("event") == "retry" else "正在恢复当前目标"
        if "target_eta" in payload:
            updates["eta"] = payload["target_eta"]
        # 未带计数的状态片段不是零进度；只在阶段切换时丢弃旧阶段计数。
        if int(payload.get("total", 0) or 0) <= 0:
            for key in ("total", "indeterminate"):
                updates.pop(key, None)
            if "total" in payload or progress.total <= 0:
                updates.pop("current", None)
        elif "current" in payload:
            updates["indeterminate"] = False
        from .progress_metrics import parse_speed, format_speed
        parsed = parse_speed(payload.get("speed", ""))
        updates.pop("speed", None)
        if parsed and (parsed[0] > 0 or self._speed_updated_at is not None):
            updates["speed_unit"] = parsed[1]
            if self._speed_updated_at is None or now - self._speed_updated_at >= 60:
                updates["speed"] = format_speed(*parsed)
                self._speed_updated_at = now
        progress = replace(progress, **updates)
        active_time = self.target_elapsed(now)
        has_counter = progress.total > 0 and "current" in updates
        if progress.counter_unit == "hashes" and has_counter:
            if self._average_base is None:
                self._average_base = (active_time, progress.current)
            base_time, base_current = self._average_base
            if active_time > base_time and progress.current >= base_current:
                progress = replace(progress, average_speed=(progress.current - base_current) / (active_time - base_time))
        if parsed and not progress.average_speed and progress.counter_unit == "hashes":
            progress = replace(progress, average_speed=parsed[0])
        targets = list(snapshot.targets)
        first_work = False
        active_indexes = ([i for i, t in enumerate(targets) if t.target_id in snapshot.batch_target_ids and t.status == "running"]
                          if snapshot.batch_target_ids else [snapshot.current_index] if 0 <= snapshot.current_index < len(targets) else [])
        for active_index in active_indexes:
            target = targets[active_index]
            worked = bool(payload.get("worked")) or (phase.endswith(":compute") and has_counter and progress.current > 0)
            first_work = first_work or worked and not target.processed
            base = getattr(self, "_batch_elapsed_base", {}).get(target.target_id, 0) if snapshot.batch_target_ids else 0
            targets[active_index] = replace(target, progress=progress,
                elapsed_seconds=base + active_time, processed=target.processed or worked)
        self.snapshot = replace(snapshot, progress=progress, targets=tuple(targets))
        if first_work:
            self._persist_targets()
        # 实时进度只回放内存，目标终局统一落盘；恢复检查点由计算后端拥有。
        self.snapshotChanged.emit(self.snapshot)

    def queue_elapsed(self, now=None):
        """本次点击开始后的累计运行用时；不随信号、字典、预设或重试重置。"""
        return self._queue_elapsed_clock.elapsed(now)

    @property
    def queue_elapsed_running(self):
        """供可见进度面板决定是否需要刷新时钟，不触发后台轮询。"""
        return self._queue_elapsed_clock.running

    def target_elapsed(self, now=None):
        """当前目标累计计算时长，准备、解压与已确认暂停均不计入。"""
        end = time.monotonic() if now is None else now
        return self._compute_seconds + (max(0, end - self._compute_started_at)
                                       if self._compute_started_at is not None else 0)

    def _on_target_started(self, hash_file):
        targets = list(self.snapshot.targets)
        index = next((i for i, target in enumerate(targets) if target.target_id == hash_file), -1)
        if index < 0:
            index = next((i for i, target in enumerate(targets) if target.hash_file == hash_file), -1)
        if index < 0:
            return
        hash_file = targets[index].hash_file
        self._target_started_at = time.monotonic()
        self._compute_started_at = None
        self._compute_seconds = 0.0
        self._average_base = None
        self._speed_updated_at = None
        self._paused_at = None
        self._paused_seconds = 0.0
        self._recovering_progress = False
        progress = CrackProgress(title="准备跑包", detail="正在准备当前目标。")
        self._found_passwords.pop(hash_file, None)
        targets[index] = replace(targets[index], status="running", progress=progress, elapsed_seconds=0,
                                 result_file="", note="", found_dictionary="")
        self.snapshot = replace(self.snapshot, current_index=int(index), targets=tuple(targets),
                                progress=progress, started_at=self._target_started_at, batch_target_ids=())
        self._persist_targets()
        self.snapshotChanged.emit(self.snapshot)

    def _on_target_done(self, payload):
        index = int(payload.get("index", -1))
        targets = list(self.snapshot.targets)
        if payload.get("target_id"):
            index = next((i for i, target in enumerate(targets) if target.target_id == payload["target_id"]), -1)
        elif payload.get("hash_file"):
            index = next((i for i, target in enumerate(targets) if target.hash_file == payload["hash_file"]), -1)
        if not (0 <= index < len(targets)):
            return
        current = targets[index]
        cancelled = (payload.get("cancelled") or self.snapshot.task_state == "stopping"
                     or self._shutting_down)
        if current.status == "running" and self._target_started_at:
            base = getattr(self, "_batch_elapsed_base", {}).get(current.target_id, 0) if self.snapshot.batch_target_ids else 0
            current = replace(current, elapsed_seconds=base + self.target_elapsed())
        current = replace(current, progress=replace(current.progress, indeterminate=False, guess=""),
                          processed=current.processed or bool(payload.get("worked")))
        if payload.get("cracked"):
            password = str(payload.get("password", ""))
            self._final_passwords[current.target_id] = password
            if payload.get("password_encoded"):
                self._encoded_passwords.add(current.target_id)
            else:
                self._encoded_passwords.discard(current.target_id)
            # 找到密码与文档导出是两件事；先保存密码，导出失败不能变成未找到。
            targets[index] = replace(current, status="cracked", selected=False, result_file="",
                                     found_dictionary=str(payload.get("found_dictionary", "") or ""),
                                     note="已跑出，正在保存密码文档。")
            self.snapshot = replace(self.snapshot, targets=tuple(targets))
            self._stage_history_completion(targets[index])
            self._persist_targets()
            self._publish_completion_snapshot()
            self._after_state_commit(lambda: self._finish_cracked(current.target_id, dict(payload), cancelled))
        elif cancelled and not payload.get("error"):
            targets[index] = replace(current, status="interrupted" if current.processed else "pending", note="已取消；存在有效检查点时可续跑。")
            self.snapshot = replace(self.snapshot, targets=tuple(targets))
            self._persist_targets()
            self._publish_completion_snapshot()
        elif payload.get("error"):
            targets[index] = replace(current, status="failed", note=payload["error"])
            self.snapshot = replace(
                self.snapshot, targets=tuple(targets), last_error=str(payload["error"]),
            )
            self._persist_targets()
            self._publish_completion_snapshot()
            self.messageGenerated.emit(f"{current.ssid or Path(current.source).name} 失败：{payload['error']}", "error")
        elif payload.get("incomplete"):
            targets[index] = replace(current, status="interrupted", note=payload.get("note") or "部分字典不可读取，未完整跑完；修复来源后可继续。")
            self.snapshot = replace(self.snapshot, targets=tuple(targets))
            self._persist_targets()
            self._publish_completion_snapshot()
        else:
            targets[index] = replace(current, status="exhausted", note=payload.get("note") or "字典与掩码已跑完，未出结果。")
            self.snapshot = replace(self.snapshot, targets=tuple(targets))
            self._stage_history_completion(targets[index])
            self._persist_targets()
            self._publish_completion_snapshot()
            self.messageGenerated.emit(
                f"{current.ssid or Path(current.source).name} 已跑完，未出结果。", "warning")
        self.targetsChanged.emit()

    def _finish_cracked(self, identity, payload, cancelled):
        current = next((target for target in self.snapshot.targets if target.target_id == identity), None)
        if current is None:
            return
        password = str(payload.get("password", ""))
        output_file, export_error = "", ""
        try:
            output_file = (self._write_password_file(current, password, encoded=True)
                           if payload.get("password_encoded") else self._write_password_file(current, password))
            if not output_file:
                raise OSError("结果文件路径为空")
        except Exception as exc:
            self._write_failures += 1
            export_error = f"已找到密码，但文档导出失败：{exc}。密码已保留，可修复输出目录后从文件夹右键重新导出。"
            self.snapshot = replace(self.snapshot, last_error=export_error)
            self.messageGenerated.emit(export_error, "warning")
        # Earlier callbacks may have updated other targets; never replay an old list.
        finished = replace(current, result_file=output_file, note=export_error or "已跑出，见结果文件。")
        self.snapshot = replace(self.snapshot,
            targets=tuple(finished if target.target_id == identity else target for target in self.snapshot.targets),
            found_count=self.snapshot.found_count + 1, last_cracked_file=current.hash_file)
        self._persist_targets()
        self._publish_completion_snapshot()
        self._after_state_commit(lambda: self._notify_cracked(finished, password, cancelled))

    def _notify_cracked(self, target, password, cancelled):
        if (not target.result_file or cancelled or self._state_error
                or self.snapshot.task_state == "stopping" or self._shutting_down):
            return
        display = target.ssid or Path(target.source).name
        if self._last_options.get("auto_open_dir", True):
            # 同一轮多个跑出只开一次目录；N 个资源管理器会卡死界面。
            if self._result_dir_opened_generation != self._task_generation:
                self._result_dir_opened_generation = self._task_generation
                self.resultDirectoryRequested.emit(str(Path(target.result_file).parent))
        self._found_passwords[target.hash_file] = password
        try:
            if self._password_notice_enabled():
                self.passwordFound.emit(display, target.result_file, target.hash_file)
        finally:
            self._found_passwords.pop(target.hash_file, None)
        self.messageGenerated.emit(f"{display} 已跑出，密码已写入结果文件。", "success")

    def _write_password_file(self, target, password, *, encoded=False):
        """把密码写入最终结果文件；失败抛出，由终局阻止后置动作。"""

        from .password_export import write_password_file
        return write_password_file(target, password, (self._last_options or {}).get("output_dir", ""),
                                   self.snapshot.groups, encoded=encoded)

    def _on_queue_done(self, payload):
        self._queue_elapsed_clock.finish()
        if self._worker is not None and getattr(self._worker, "rest_schedule", None) is not None:
            self._worker.rest_schedule.close()
        if self._state_committer is not None and self._state_committer.pending:
            self._pending_queue_done = dict(payload)
            return
        # 本轮目录已开过则下一轮重新允许；通知经提交序号排在本函数之前。
        self._result_dir_opened_generation = None
        generation = self._task_generation
        cancelled = bool(payload.get("cancelled", False)) or self.snapshot.task_state == "stopping" or self._shutting_down
        failed = int(payload.get("failed", 0))
        failed_jobs = payload.get("failed_jobs", ())
        cracked = max(0, int(payload.get("cracked", 0)))
        worker = self._worker
        skipped = payload.get("skipped_sources", {})
        if skipped:
            self.dictionary_availability.update_health(skipped)
        self.dictionary_availability.pending = None
        if worker is not None:
            cancelled = cancelled or worker._cancel.is_set()
            owned = {target.target_id for target in worker._targets}
            unfinished_targets = tuple(
                replace(target,
                        status="interrupted" if target.processed or target.status == "waiting" else "pending",
                        progress=replace(target.progress, indeterminate=False, guess=""),
                        note="已取消；存在有效检查点时可续跑。" if cancelled else "任务已结束但未完整跑完，可重新开始。")
                if target.target_id in owned and target.status in {"running", "paused", "waiting"}
                else target for target in self.snapshot.targets)
            # 发布空闲前统一核对本队列的瞬时状态；保留结果、勾选与恢复身份。
            if unfinished_targets != self.snapshot.targets:
                self.snapshot = replace(self.snapshot, targets=unfinished_targets)
                self._persist_targets()
                self.targetsChanged.emit()
                if self._state_committer is not None and self._state_committer.pending:
                    self._pending_queue_done = dict(payload)
                    return
            cancelled = cancelled or worker._cancel.is_set()
        storage_failed = bool(self._write_failures or self._state_error)
        finished_files = {target.hash_file for target in self.snapshot.targets
                          if target.status in {"cracked", "exhausted"}}
        unfinished = worker is not None and any(
            target.hash_file not in finished_files for target in worker._targets)
        redundant_summary = (worker is not None and len(worker._targets) == 1
                             and worker._password_result_taken and cracked == 1
                              and not failed and not storage_failed and not failed_jobs and not payload.get("error") and not skipped)
        self._worker = None
        if worker is not None:
            schedule = getattr(worker, "rest_schedule", None)
            if schedule is not None:
                schedule.close()
            worker.deleteLater()
        final = CrackTaskState.FAILED if failed or storage_failed or failed_jobs else CrackTaskState.IDLE
        self.snapshot = replace(
            self.snapshot, task_state=final.value, rest_status="", rest_can_hold=False, batch_target_ids=(),
            progress=replace(self.snapshot.progress, indeterminate=False, guess=""), started_at=0.0, current_index=-1,
            last_error=str(self._state_error or payload.get("error") or self.snapshot.last_error),
        )
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()
        if payload.get("error"):
            self.messageGenerated.emit(str(payload["error"]), "error")
        cancelled = cancelled or self._shutting_down
        if not cancelled:
            summary = f"跑包结束：跑出 {cracked} 个，失败 {failed} 个。"
            if self._write_failures:
                summary += f"\n另有 {self._write_failures} 个密码文档未导出；密码已保留，可通过文件夹右键重新导出。"
            if self._state_error:
                summary += "\n状态保存失败（不计入信号失败数）：" + self._state_error
            if failed_jobs:
                summary += f"\n有 {len(failed_jobs)} 个工作项失败；已保留失败记录与已找到的密码，未执行完成后动作。"
            if skipped:
                summary += f"\n跳过 {len(skipped)} 个不可读取的字典来源；受影响且未命中的目标尚未完整跑完，已取消完成后动作。\n" + "\n".join(skipped.values())
            self.messageGenerated.emit(summary, "success" if cracked else "warning")
            # 先完成服务终局并启动倒计时，结果订阅者的嵌套事件循环不能阻塞它。
            if (not failed and not storage_failed and not failed_jobs and not unfinished and not skipped and not payload.get("error") and not self._state_error
                    and not self._shutting_down and not self.is_busy and self._worker is None
                    and self._task_generation == generation):
                self._run_after_action()
            needs_attention = failed or storage_failed or failed_jobs or skipped or payload.get("error")
            if not redundant_summary and (not cracked or needs_attention or self._password_notice_enabled()):
                self.taskFinishedNotice.emit("跑包结果", summary + "\n密码见各目标结果文件。")
        else:
            summary = "跑包已停止；已有检查点保留。"
            if failed or storage_failed or failed_jobs or payload.get("error"):
                reasons = [self._state_error, payload.get("error")]
                if self._write_failures:
                    reasons.append(f"另有 {self._write_failures} 个密码文档未导出，可通过文件夹右键重新导出。")
                reasons.extend(t.note for t in self.snapshot.targets
                               if t.status == "failed" and (worker is None or t.target_id in owned))
                reasons.extend(failed_jobs)
                details = list(dict.fromkeys(str(reason).strip() for reason in reasons if reason))
                if not details and self.snapshot.last_error:
                    details.append(self.snapshot.last_error)
                summary = f"跑包已停止；本轮有 {failed} 个信号失败。已有检查点保留，以下为本轮错误汇总："
                summary += "\n" + ("\n".join(details) if details else "错误原因未返回，请保留本次日志以便检查。")
            self.messageGenerated.emit(summary, "error" if failed or storage_failed or failed_jobs or payload.get("error") else "info")
        try:
            finished = tuple(t for t in self.snapshot.targets if t.status in {"cracked", "exhausted"})
            if finished and not self._state_error:
                root = self.work_dir()
                retained = self.snapshot.targets
                self.cache_maintenance.enqueue(lambda cancel: __import__(
                    "modules.crack_services.cache_cleanup", fromlist=["cleanup_finished_sessions"]
                    ).cleanup_finished_sessions(root, finished, cancel, self.cache_maintenance.warning.emit, retained))
        except (OSError, RuntimeError, ValueError) as exc:
            self.messageGenerated.emit(f"已完成会话保留，后台清理未能启动：{exc}。", "warning")

    def _run_after_action(self):
        """结果已落盘后启动服务拥有的 30 秒可取消倒计时。"""

        if (self._shutting_down or self.is_busy or self._state_error or self._write_failures
                or self.snapshot.last_error):
            return
        try:
            action = str(self._current_preferences().get("after_action", "none") or "none")
        except Exception as exc:
            self.messageGenerated.emit(f"无法读取最新完成后设置，已跳过电源动作：{exc}", "error")
            return
        if action not in {"sleep", "hibernate", "shutdown"}:
            return
        if self.wordlist_tools.is_busy:
            self.messageGenerated.emit("字典工具仍在处理文件，本次跑包结束后的电源动作已跳过。", "warning")
            return
        self.completion_action.start(action)

    def shutdown(self):
        """应用退出时请求取消；运行时等 activityChanged 确认清理完成。"""

        self._shutting_down = True
        self._deferred_imports.clear()
        self.completion_action.shutdown()
        self.wordlist_tools.shutdown()
        self.stop_async()


class _CrackQueueWorker(QObject):
    """队列编排器：逐个目标起 HashcatRunner，串行、可取消。"""

    progress = Signal(dict)
    message = Signal(str, str)
    targetStarted = Signal(str)
    targetDone = Signal(dict)
    queueDone = Signal(dict)
    preflightReady = Signal(object)

    def __init__(self, service, exe, indexes, dictionaries, mask, options, parent=None):
        super().__init__(parent)
        self._service = service
        self._exe = exe
        self._indexes = list(indexes)
        self._targets = tuple(service.snapshot.targets[index] for index in indexes)
        self._name_targets = service.snapshot.targets
        self._dictionaries = list(dictionaries)
        self._mask = mask
        self._options = dict(options)
        from .gpu_backend import GpuBackendPolicy
        gpu = CaptureSettingsManager.normalize_gpu_settings(options)
        self._gpu_policy = GpuBackendPolicy(gpu["use_cuda"], gpu["gpu_identity"], bool(gpu["gpu_device"]))
        service._last_options = dict(options)
        from .wordlist_process import ProcessCancellation
        self._cancel = ProcessCancellation()
        self._preflight_decision = Event()
        self._skipped_sources = {}
        self.preflightReady.connect(self._publish_preflight)
        self._runner = None
        self._thread = None
        self._cracked = 0
        self._failed = 0
        self._failed_jobs = []
        self._password_result_taken = False
        rest_options = CaptureSettingsManager.normalize_rest_settings(options)
        from .rest_schedule import RestSchedule
        self.rest_schedule = RestSchedule(self, rest_options["rest_interval_minutes"],
                                         rest_options["rest_duration_minutes"],
                                         enabled=rest_options["rest_enabled"])

    def start(self):
        """在守护线程中串行执行队列；QObject 本体留在主线程收信号。"""

        self._thread = Thread(target=self._run_queue, daemon=True, name="WinBoxCrackQueue")
        self._thread.start()

    def create_runner(self, runner_type, plan):
        """所有字典、预设、信号和重试共用本队列的休息控制器。"""
        return self.rest_schedule.wrap(runner_type, plan, self.message.emit)

    def runner_request_pause(self, paused):
        return self.rest_schedule.manual_pause(paused)

    def runner_request_stop(self):
        self._cancel.set()
        if self.rest_schedule is not None:
            self.rest_schedule.close()
        self._preflight_decision.set()
        runner = self._runner
        if runner is not None:
            runner.request_stop()

    def _publish_preflight(self, report):
        """在主线程回放报告，后台等待用户决定时仍可立即取消。"""
        if self._service is not None:
            self._service.dictionary_availability.publish(self, report)

    def _run_queue(self):
        index = -1
        error = ""
        from .timeout_recovery import TimeoutRecovery
        recovery = TimeoutRecovery()
        try:
            from .dictionary_availability import preflight_sources
            from .dictionary_sources import TEXT_SUFFIXES
            from .dictionary_completion import DictionaryCompletion
            from .dictionary_availability import path_key
            plans = [self._build_plan(target, index) for target, index in zip(self._targets, self._indexes)]
            batched = bool(self._options.get("gpu_dictionary_batch") and plans and not plans[0].cpu_only)
            from .ssid_candidate import candidates_for_targets
            batch_names = (candidates_for_targets(self._name_targets)
                           if batched and self._options.get("try_ssid_password") else ())
            from .gpu_batch_results import receipt_for
            from .gpu_batch_workspaces import BatchWorkspaces
            batch_session = BatchWorkspaces(self._service.work_dir(), self._exe, self.message.emit)
            if self._exe and Path(self._exe).is_file():
                batch_session.recover(self._cancel)
            retained = []
            for target, target_index, plan in zip(self._targets, self._indexes, plans):
                recovered = receipt_for(plan, target.target_id)
                if recovered is None:
                    retained.append((target, target_index, plan))
                else:
                    self._cracked += 1
                    self.targetDone.emit(dict(recovered, target_id=target.target_id, index=target_index, hash_file=target.hash_file))
            self._targets = tuple(item[0] for item in retained)
            self._indexes = [item[1] for item in retained]
            plans = [item[2] for item in retained]
            if not plans:
                return
            completed, sources = [], []
            for source in self._dictionaries:
                name = source["path"] if isinstance(source, dict) else source
                path = CaptureSettingsManager.resolve_path(name)
                if (path.suffix.lower() in TEXT_SUFFIXES and all(
                        DictionaryCompletion(plan, (path_key(path), "")).exists() for plan in plans)):
                    completed.append(str(path))
                else:
                    sources.append(source)
            report = preflight_sources(sources, self._cancel)
            report["has_ssid_candidates"] = bool(batch_names) or any(plan.ssid_candidate for plan in plans)
            report["paths"] = tuple(dict.fromkeys((*completed, *report["paths"])))
            report["roots"].update({path_key(path): (path_key(path),) for path in completed})
            self._source_roots = report["roots"]
            self._dictionaries = report["paths"]
            self._skipped_sources.update(report["failures"])
            self.preflightReady.emit(report)
            self._preflight_decision.wait()
            if self._cancel.is_set():
                raise InterruptedError()
            if not self._dictionaries and not self._mask and not report["has_ssid_candidates"]:
                raise ValueError("没有可读取的字典，无法启动。请修复路径或权限，或启用可用字典后重试。")
            rounds = self._build_preset_rounds(self._dictionaries, force=batched)
            if batched:
                from .gpu_batch_queue import run_gpu_batches
                run_gpu_batches(self, recovery, plans, rounds, batch_session, name_candidates=batch_names)
            elif rounds:
                self._run_preset_rounds(recovery, plans, rounds)
            else:
                for position, index in enumerate(self._indexes):
                    if self._cancel.is_set():
                        break
                    target = self._targets[position]
                    self.targetStarted.emit(target.target_id)
                    self.message.emit(f"开始第 {position + 1}/{len(self._indexes)} 个：{target.ssid or Path(target.source).name}。", "info")
                    plan = replace(plans[position], dictionaries=tuple(self._dictionaries))
                    if self._options.get("try_ssid_password") and not plan.ssid_candidate:
                        self.message.emit("当前信号名称未知或不符合口令长度要求，跳过名称尝试，继续可用字典/掩码。", "warning")
                    from .preset_completion import PresetCompletion
                    completion = PresetCompletion(plan, self._options, self._source_roots,
                        lambda ids: self.progress.emit({"event": "preset_completed", "target_id": target.target_id, "ids": ids}))
                    plan.completion_callback = completion.update
                    completion.update()
                    runner_type = NativeCpuRunner if plan.cpu_only else HashcatRunner
                    box = recovery.run(self, plan, runner_type)
                    if self._skipped_sources and not box.get("cracked") and not box.get("error"):
                        box = dict(box, incomplete=True, exhausted=False)
                    if box.get("cracked"):
                        self._cracked += 1
                    if box.get("error") and not box.get("cracked"):
                        self._failed += 1
                    self._failed_jobs.extend(box.get("failed_jobs", ()))
                    if box.get("cancelled"):
                        self._cancel.set()
                    if box.get("unsupported_cpu") and not box.get("cracked"):
                        self.message.emit("该信号与当前 CPU 后端不兼容，已跳过并继续下一信号；请使用 GPU 或重新导入准确的 M2 组合。", "warning")
                    self.targetDone.emit(dict(box, index=index, target_id=target.target_id, hash_file=target.hash_file, cancelled=self._cancel.is_set()))
                    if self._cancel.is_set() or not recovery.continue_queue(box):
                        remaining = len(self._indexes) - position - 1
                        if box.get("error") and remaining and not self._cancel.is_set():
                            self.message.emit(f"队列遇错已停止，剩余 {remaining} 个目标尚未开始。请先解决上述错误。", "warning")
                        break
        except InterruptedError:
            self._cancel.set()
            if index >= 0:
                self.targetDone.emit({"index": index, "target_id": target.target_id, "hash_file": target.hash_file, "cancelled": True})
            else:
                for box in self._unfinished_boxes(True, ""):
                    self.targetDone.emit(box)
        except Exception as exc:
            logging.getLogger(__name__).exception("Crack queue execution failed")
            error = f"跑包队列失败：{type(exc).__name__}: {exc}。请检查任务配置后重试。"
            self._failed += 1
            if index >= 0:
                self.targetDone.emit({"index": index, "target_id": target.target_id, "hash_file": target.hash_file, "error": error})
            else:
                for box in self._unfinished_boxes(self._cancel.is_set(), error):
                    self.targetDone.emit(box)
        finally:
            self._runner = None
            self._service = None
            self.queueDone.emit({
                "cancelled": self._cancel.is_set(),
                "failed": self._failed,
                "failed_jobs": tuple(self._failed_jobs),
                "cracked": self._cracked,
                "error": error,
                "skipped_sources": dict(self._skipped_sources),
            })

    def _unfinished_boxes(self, cancelled, error):
        """已开始但未终局的目标补终局盒，只用于队列异常收尾，正常流程不调用。

        预设路径不经过 index/target 循环变量，异常时靠它补发 targetDone，
        否则快照永久 running 且清不掉。
        """
        boxes = []
        started = getattr(self, "_round_started", None) or {}
        emitted = getattr(self, "_round_emitted", None)
        if emitted is None:
            emitted = self._round_emitted = set()
        for target_id, position in started.items():
            if target_id in emitted:
                continue
            target = self._targets[position]
            box = {"index": self._indexes[position], "target_id": target_id,
                   "hash_file": target.hash_file}
            if cancelled:
                box["cancelled"] = True
            if error:
                box["error"] = error
            boxes.append(box)
            emitted.add(target_id)
        return boxes

    def _run_preset_rounds(self, recovery, plans, rounds):
        """按预设逐轮跑包：每轮用一个预设跑完所有未出结果的信号，再进下一轮。

        参数 recovery 是统一恢复控制器；plans 是各目标全量计划（设备与会话基线）；
        rounds 是 [(预设ID, 预设名, [字典条目])]。名称尝试只在首轮，掩码只在末轮；
        每个目标跳过已跑过的预设（completed_preset_ids）；单个信号失败只中断该信号，
        其余信号继续；信号跑完最后一个剩余预设立即终局，其余信号进入“等待下一轮预设”。
        """
        from .preset_completion import PresetCompletion
        total_rounds = len(rounds)
        finished = {}
        emitted = set()
        ran = {}
        stop_rounds = False
        incomplete_ids = set()
        started = {}
        self._round_started = started
        self._round_emitted = emitted
        preset_ids = [preset_id for preset_id, _name, _entries in rounds]
        remaining = {
            target.target_id: [preset_id for preset_id in preset_ids
                               if preset_id not in target.completed_preset_ids]
            for target in self._targets}
        if not any(remaining[target.target_id] for target in self._targets):
            self.message.emit("所选信号已跑过所选全部预设，无需重复跑包；需要重跑请先清除已跑字典预设记录。", "info")
            return
        for number, (preset_id, name, entries) in enumerate(rounds):
            if self._cancel.is_set() or stop_rounds:
                break
            live = [position for position, target in enumerate(self._targets)
                    if target.target_id not in finished and preset_id in remaining[target.target_id]]
            if not live:
                continue
            last = number == total_rounds - 1
            self.message.emit(f"第 {number + 1}/{total_rounds} 轮预设：{name}，{len(live)} 个信号待跑。", "info")
            for position in live:
                if self._cancel.is_set():
                    break
                index = self._indexes[position]
                target = self._targets[position]
                self.targetStarted.emit(target.target_id)
                started[target.target_id] = position
                plan = replace(plans[position], dictionaries=tuple(entries),
                               eta_scope=f"当前信号的当前预设（{name}）",
                               ssid_candidate=plans[position].ssid_candidate if number == 0 else b"",
                               mask=str(self._mask or "") if last else "")
                if number == 0 and self._options.get("try_ssid_password") and not plan.ssid_candidate:
                    self.message.emit("当前信号名称未知或不符合口令长度要求，跳过名称尝试，继续可用字典/掩码。", "warning")
                completion = PresetCompletion(plan, self._options, self._source_roots,
                    lambda ids, target_id=target.target_id: self.progress.emit(
                        {"event": "preset_completed", "target_id": target_id, "ids": ids}))
                plan.completion_callback = completion.update
                completion.update()
                runner_type = NativeCpuRunner if plan.cpu_only else HashcatRunner
                box = recovery.run(self, plan, runner_type)
                if self._skipped_sources and not box.get("cracked") and not box.get("error"):
                    box = dict(box, incomplete=True, exhausted=False)
                self._failed_jobs.extend(box.get("failed_jobs", ()))
                if box.get("unsupported_cpu") and not box.get("cracked"):
                    self.message.emit("该信号与当前 CPU 后端不兼容，已跳过并继续下一信号；请使用 GPU 或重新导入准确的 M2 组合。", "warning")
                ran[target.target_id] = box
                if box.get("incomplete") and not box.get("cracked") and not box.get("error"):
                    incomplete_ids.add(target.target_id)
                if box.get("cancelled"):
                    self._cancel.set()
                # 取消仍须提交当前返回值，不能丢弃已确认密码或清理错误。
                release = (box.get("cracked") or box.get("error") or box.get("unsupported_cpu")
                           or self._cancel.is_set())
                if not release:
                    if preset_id in remaining[target.target_id]:
                        remaining[target.target_id].remove(preset_id)
                    release = not remaining[target.target_id]
                box = dict(box, index=index, target_id=target.target_id, hash_file=target.hash_file,
                           cancelled=self._cancel.is_set())
                if release:
                    finished[target.target_id] = box
                    self._emit_target_done(box)
                else:
                    self.progress.emit({"event": "round_waiting", "target_id": target.target_id})
                if self._cancel.is_set() or not recovery.continue_queue(box):
                    stop_rounds = True
                    break
        for position, index in enumerate(self._indexes):
            target = self._targets[position]
            if target.target_id in emitted:
                continue
            if target.target_id in finished:
                box = finished[target.target_id]
            elif target.target_id in ran:
                box = dict(ran[target.target_id], index=index, target_id=target.target_id, hash_file=target.hash_file)
                if target.target_id in incomplete_ids or remaining[target.target_id]:
                    box = dict(box, incomplete=True, exhausted=False)
            else:
                continue
            self._emit_target_done(dict(box, cancelled=box.get("cancelled") or self._cancel.is_set()))

    def _emit_target_done(self, box):
        """终局汇总：已计数并发布的终局不再于收尾循环重复处理。"""

        emitted = self._round_emitted
        target_id = box["target_id"]
        if target_id in emitted:
            return
        emitted.add(target_id)
        if box.get("cracked"):
            self._cracked += 1
        if box.get("error") and not box.get("cracked"):
            self._failed += 1
        self.targetDone.emit(box)

    def _build_preset_rounds(self, dictionaries, force=False):
        """按运行时最新勾选状态生成逐轮预设列表。

        只有当前仍在勾选列表里的预设参与；未勾选、分支为空或全部字典被排除的
        预设直接不进队列。返回 [(预设ID, 预设名, [可用字典])]。
        """
        rounds = []
        if not force and not self._options.get("preset_sequential"):
            return rounds
        from .dictionary_availability import path_key
        selected = set(self._options.get("selected_dictionary_presets", ()))
        for preset in self._options.get("dictionary_presets", ()):
            if preset.get("id") not in selected:
                continue
            members = []
            for entry in preset.get("dictionaries", ()):
                if not entry.get("enabled"):
                    continue
                root = path_key(CaptureSettingsManager.resolve_path(entry["path"]))
                excluded = {path_key(CaptureSettingsManager.resolve_path(item))
                            for item in entry.get("excluded_paths", ())}
                for candidate in dictionaries:
                    key = path_key(candidate)
                    if ((key == root or key.startswith(root + os.sep))
                            and not any(key == rule or key.startswith(rule + os.sep)
                                        for rule in excluded)):
                        members.append(candidate)
            members = tuple(dict.fromkeys(members))
            if members:
                rounds.append((str(preset.get("id", "")), str(preset.get("name", "")), members))
        return rounds

    def _build_plan(self, target, index, dictionaries=None, mask=None, ssid=True):
        from .ssid_candidate import candidate_for_target
        identity = hashlib.sha256(str(Path(target.hash_file).resolve()).encode("utf-8")).hexdigest()[:20]
        if target.attempt:
            identity += f"-{target.attempt}"
        session_dir = self._service.work_dir() / f"session-{identity}"
        session_dir.mkdir(parents=True, exist_ok=True)
        compute_mode = str(self._options.get("compute_mode", "gpu") or "gpu")
        gpu_device = str(self._options.get("gpu_device", "") or "").strip()
        if compute_mode == "cpu":
            device_ids: tuple = ()
            cpu_only = True
        else:
            device_ids = (gpu_device,) if gpu_device else ()
            cpu_only = False
        try:
            workload = max(1, min(int(self._options.get("workload", 3)), 4))
        except (TypeError, ValueError):
            workload = 3
        try:
            cpu_threads = max(0, min(int(self._options.get("cpu_threads", 0)), 64))
        except (TypeError, ValueError):
            cpu_threads = 0
        return HashcatPlan(
            exe=self._exe,
            hash_file=target.hash_file,
            mode=target.mode,
            dictionaries=tuple(self._dictionaries if dictionaries is None else dictionaries),
            ssid_candidate=(candidate_for_target(target) if self._options.get("try_ssid_password") else b"")
                if ssid else b"",
            dictionary_cache=self._service.work_dir() / "dictionary-cache",
            eta_stats=self._service._eta_stats,
            skipped_sources=self._skipped_sources,
            mask=str(self._mask if mask is None else mask or ""),
            device_ids=device_ids,
            devices=tuple(self._service.snapshot.devices),
            workload=workload,
            cpu_threads=cpu_threads,
            cpu_only=cpu_only,
            use_cuda=self._gpu_policy.use_cuda if not cpu_only else False,
            gpu_policy=self._gpu_policy if not cpu_only else None,
            session_name=f"wb-{identity}",
            session_dir=session_dir,
            potfile=session_dir / "hashcat.potfile",
        )


__all__ = ["CrackService"]
