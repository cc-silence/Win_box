"""跑包常驻服务：目标队列、快照回放与 worker 生命周期。"""

import hashlib
import logging
import time
from dataclasses import asdict, replace
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, Signal, Slot

from modules.config_services.capture_settings_manager import CaptureSettingsManager

from .hashcat_runner import HashcatPlan, HashcatRunner
from .native_cpu_runner import NativeCpuRunner
from .models import CrackProgress, CrackSnapshot, CrackTarget, CrackTaskState
from .background_job import CrackBackgroundJob


class CrackService(QObject):
    """长期持有跑包目标与 hashcat 会话，页面只订阅快照。

    信号 snapshotChanged 回放 CrackSnapshot；messageGenerated 进跑包信息窗；
    settingsMessageGenerated 进跑包设置页右侧信息窗（探测、基准与设备消息）；
    passwordFound 携带 (目标显示名, 结果文件, 取密码钥匙)（绝不带密码，密码
    由页面经 take_found_password 一次性取走显示）；taskFinishedNotice 发终局
    弹窗文本。跑出的密码只写结果文件与内存一次传递，不进配置、日志与快照。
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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.snapshot = CrackSnapshot()
        self._worker = None
        self._found_passwords = {}
        self._last_options = {}
        self._shutting_down = False
        self._write_failures = 0
        self._background_job = None
        self._state_store = None
        self._state_error = ""
        self._target_started_at = 0.0
        self._average_base = None
        self._speed_updated_at = None
        self._paused_at = None
        self._paused_seconds = 0.0

    def configure_state(self, settings_manager):
        """绑定持久存储一次；页面释放后仍由服务保存，迁移旧名单。"""
        if self._state_store is not None:
            return
        from .state_store import CrackStateStore
        store = CrackStateStore(settings_manager)
        try:
            saved = store.load()
            self.set_saved_targets(saved)
            self._state_store = store
            self._persist_targets()
        except (OSError, ValueError) as exc:
            self._state_error = f"读取目标状态失败：{exc}。请检查状态文件与目录权限。"
            self.snapshot = replace(self.snapshot, last_error=self._state_error)

    def _persist_targets(self):
        """在发布结果前保存；失败会阻止后置动作并取消当前队列。"""
        if self._state_store is None:
            return not self._state_error
        try:
            self._state_store.save(self.saved_targets_snapshot())
            return True
        except (OSError, ValueError) as exc:
            self._state_error = f"保存目标状态失败：{exc}。结果文件已保留，请检查目录权限和剩余空间。"
            self.snapshot = replace(self.snapshot, last_error=self._state_error)
            self.messageGenerated.emit(self._state_error, "error")
            if self._worker is not None:
                self._worker.runner_request_stop()
            return False

    @property
    def is_busy(self):
        """返回是否有跑包任务占用 hashcat。"""

        return self._background_job is not None or self.snapshot.task_state in {
            CrackTaskState.STARTING.value,
            CrackTaskState.RUNNING.value,
            CrackTaskState.PAUSED.value,
            CrackTaskState.STOPPING.value,
        }

    def work_dir(self):
        """返回本机会话中间目录（归一化 22000、restore、potfile 落这里）。"""

        path = Path.home() / "AppData" / "Local" / "WinBox" / "crack-work"
        path.mkdir(parents=True, exist_ok=True)
        return path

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

    def import_files_async(self, paths, settings, ssid_map=None):
        """后台校验导入并追加到队列；界面不阻塞，主线程不碰文件解析。"""

        if self._shutting_down or self.is_busy:
            return False
        work = Path.home() / "AppData" / "Local" / "WinBox" / "crack-work" / f"import-{uuid4().hex}"
        options = dict(settings or {})
        return self._start_background("import", (tuple(paths), work, options.get("output_dir", ""), dict(ssid_map or {})))

    def remove_targets(self, indexes):
        """移除指定下标的目标；运行中只允许删未开始的，主线程调用。"""

        if self.is_busy:
            self.messageGenerated.emit("队列运行期间不能删除目标，请先停止。", "warning")
            return 0
        kept = [
            item for index, item in enumerate(self.snapshot.targets)
            if index not in set(indexes)
            or (self.is_busy and item.status == "running")
        ]
        removed = len(self.snapshot.targets) - len(kept)
        self.snapshot = replace(self.snapshot, targets=tuple(kept))
        self._persist_targets()
        self.snapshotChanged.emit(self.snapshot)
        return removed

    def clear_targets(self):
        """清空未开始的目标，保留正在跑的；返回清掉条数，主线程调用。"""

        return self.remove_targets([
            index for index, item in enumerate(self.snapshot.targets)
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

        return self._start_background("probe", (resolved,))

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

        return self._start_background("benchmark", (resolved,))

    def _start_background(self, kind, arguments):
        """登记互斥和取消句柄后启动，结果只在服务所属线程合并。"""
        if self._shutting_down or self.is_busy:
            return False
        job = CrackBackgroundJob(kind, arguments)
        job.completed.connect(self._on_background_done, Qt.QueuedConnection)
        self._background_job = job
        self.snapshot = replace(self.snapshot, task_state="starting",
                                progress=CrackProgress(title={"import": "正在导入", "probe": "正在检测设备", "benchmark": "正在测试性能", "power": "正在执行电源动作"}[kind]))
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()
        try:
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
                self.snapshot = replace(self.snapshot, targets=self.snapshot.targets + targets)
                self._persist_targets()
                for note in notes:
                    self.messageGenerated.emit(note, "info")
                if targets:
                    self.targetsChanged.emit()
            elif job.kind == "probe":
                version, devices, warnings = job.result
                self.snapshot = replace(self.snapshot, devices=tuple(devices), hashcat_version=version)
                self.devicesChanged.emit(tuple(devices))
                if version:
                    settings_channel.emit(f"hashcat {version}，检测到 {len(devices)} 个计算设备。", "success" if devices else "warning")
                for warning in warnings:
                    settings_channel.emit(warning, "warning")
            elif job.kind == "power":
                self.messageGenerated.emit(str(job.result), "info")
            else:
                import re
                code, text = job.result
                speeds = re.findall(r"Speed\.#\d+.*?:\s*(.+)", text)
                settings_channel.emit(
                    "基准（22000）：" + "；".join(speeds[:8]) if code == 0 and speeds else f"基准测试未成功（退出码 {code}），请检查设备运行时。",
                    "success" if code == 0 and speeds else "error")
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()

    # ---------------- 跑包任务 ----------------

    def start_async(self, settings):
        """按配置启动队列跑包；每种拒绝都播报具体缺什么，不说空话。"""

        if self._shutting_down:
            return False
        if self._state_error:
            self.messageGenerated.emit(self._state_error, "error")
            return False
        if self.is_busy or self._worker is not None:
            running = sum(1 for item in self.snapshot.targets if item.status == "running")
            self.messageGenerated.emit(
                f"已有跑包任务在跑（{running} 个目标进行中），先取消再开新的。", "warning")
            return False
        options = dict(settings or {})
        cpu_only = options.get("compute_mode") == "cpu"
        exe = self.resolve_exe(options.get("hashcat_path", ""))
        if not cpu_only and not exe:
            self.messageGenerated.emit("hashcat 路径为空，请先在跑包设置中选择 hashcat.exe。", "warning")
            return False
        if not cpu_only and not Path(exe).is_file():
            self.messageGenerated.emit(f"hashcat 不存在：{exe}，请在跑包设置中重选。", "error")
            return False
        if not any(t.selected for t in self.snapshot.targets):
            self.messageGenerated.emit("没有勾选目标，请先勾选需要跑包的目标。", "warning")
            return False
        pending = [i for i, t in enumerate(self.snapshot.targets) if t.selected and t.status in {"pending", "failed"}]
        if not pending:
            states = {item.status for item in self.snapshot.targets}
            hint = "目标都已跑完，用右键“重新跑选中”可再跑。" if states else "请先点“导入握手包”。"
            self.messageGenerated.emit(f"没有待跑目标。{hint}", "warning")
            return False
        dictionaries = [
            str(CaptureSettingsManager.resolve_path(entry.get("path", "")))
            for entry in (options.get("dictionaries") or [])
            if isinstance(entry, dict) and entry.get("enabled") and str(entry.get("path", "")).strip()
        ]
        mask = str(options.get("mask", "") or "").strip()
        if cpu_only and mask:
            self.messageGenerated.emit("本机 CPU 后端暂不支持掩码，请清空掩码使用字典，或选择 GPU。", "warning")
            return False
        if not dictionaries and not mask:
            self.messageGenerated.emit("没有启用字典且掩码为空，请先在跑包设置中添加字典。", "warning")
            return False
        missing = [path for path in dictionaries if not Path(path).exists()]
        if missing:
            names = "、".join(Path(path).name for path in missing[:3])
            more = f"等共 {len(missing)} 个" if len(missing) > 3 else ""
            self.messageGenerated.emit(f"字典文件缺失：{names}{more}，请检查路径或重新添加。", "error")
            return False
        self._write_failures = 0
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
        """暂停/继续当前目标；暂停只落检查点，恢复从断点继续。"""

        if self._worker is not None and self._worker._options.get("compute_mode") == "cpu":
            self.messageGenerated.emit("CPU 后端请使用停止与重新开始，已提交字典检查点会自动恢复。", "warning")
            return False
        if not HashcatRunner.SUPPORTS_PAUSE:
            self.messageGenerated.emit("当前 Windows 后台启动方式不支持 Hashcat 控制台暂停；可取消任务，已有有效检查点才可续跑。", "warning")
            return False
        worker = self._worker
        if worker is None or self.snapshot.task_state not in {"running", "paused"}:
            return False
        worker.runner_request_pause(bool(paused))
        now = time.monotonic()
        if paused and self._paused_at is None:
            self._paused_at = now
        elif not paused and self._paused_at is not None:
            self._paused_seconds += now - self._paused_at
            self._paused_at = None
        state = CrackTaskState.PAUSED.value if paused else CrackTaskState.RUNNING.value
        self.snapshot = replace(self.snapshot, task_state=state)
        self.snapshotChanged.emit(self.snapshot)
        self.messageGenerated.emit("已发送暂停请求。" if paused else "已发送继续请求。", "info")
        return True

    def stop_async(self):
        """请求停止；先发 q 优雅退出，超时强杀，现场保留可续跑。"""

        if self._background_job is not None:
            self._background_job.cancel.set()
            self.snapshot = replace(self.snapshot, task_state="stopping")
            self.snapshotChanged.emit(self.snapshot)
            return True
        worker = self._worker
        if worker is None or not self.is_busy:
            return False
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
        """页面一次性取走某目标的密码明文用于显示；取后即删，不落盘以外留存。"""

        return self._found_passwords.pop(str(source or ""), "")

    def password_for_display(self, target):
        """取目标密码供表格展示：内存优先，否则读结果文件，都没有返回空串。"""

        if target is None:
            return ""
        remembered = self._found_passwords.get(str(target.hash_file or ""))
        if remembered:
            return remembered
        if not target.result_file:
            return ""
        try:
            text = Path(str(target.result_file or "")).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return ""
        _head, _, password = text.rstrip("\r\n").split("\n")[-1].partition("\t")
        _head, _, password = password.partition("\t")
        return password

    def saved_targets_snapshot(self):
        """返回可落盘的目标列表（含状态与结果文件，不含密码）。"""

        return [
            {
                "hash_file": CaptureSettingsManager._portable_optional_path(item.hash_file),
                "source": CaptureSettingsManager._portable_optional_path(item.source),
                "mode": str(item.mode or "22000"),
                "ssid": str(item.ssid or ""),
                "bssid": str(item.bssid or ""),
                "status": str(item.status or "pending"),
                "note": str(item.note or ""),
                "result_file": CaptureSettingsManager._portable_optional_path(item.result_file),
                "selected": item.selected,
                "progress": asdict(replace(item.progress, guess="")),
                "elapsed_seconds": item.elapsed_seconds,
                "attempt": item.attempt,
            }
            for item in self.snapshot.targets
        ]

    def set_saved_targets(self, saved):
        """从配置恢复目标列表；running 一律打回 pending，不发多余信号。"""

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
                items.append(CrackTarget(
                    hash_file=hash_file,
                    source=str(CaptureSettingsManager.resolve_path(entry["source"])) if entry.get("source") else "",
                    mode=str(entry.get("mode", "22000") or "22000"),
                    ssid=str(entry.get("ssid", "") or ""),
                    bssid=str(entry.get("bssid", "") or ""),
                    status=status if status in {"pending", "failed", "exhausted", "cracked"} else "pending",
                    note=str(entry.get("note", "") or ""),
                    result_file=str(CaptureSettingsManager.resolve_path(entry["result_file"])) if entry.get("result_file") else "",
                    selected=CaptureSettingsManager._bool(entry.get("selected"), False),
                    progress=progress_from_record(entry.get("progress")),
                    elapsed_seconds=CaptureSettingsManager._clamp_float(entry.get("elapsed_seconds", 0), 0, 315360000, 0),
                    attempt=CaptureSettingsManager._clamp_int(entry.get("attempt", 0), 0, 2147483647, 0),
                ))
        if items:
            self.snapshot = replace(self.snapshot, targets=tuple(items))
            self.snapshotChanged.emit(self.snapshot)

    def reset_targets(self, indexes):
        """中断目标沿用断点；已完成目标显式重跑时换新尝试身份，保留旧文件。"""

        if self.is_busy:
            return
        wanted = set(indexes or ())
        targets = [
            replace(item, status="pending", note="待跑。", selected=True,
                    attempt=item.attempt + (item.status in {"cracked", "exhausted"}))
            if index in wanted and item.status != "running" else item
            for index, item in enumerate(self.snapshot.targets)
        ]
        self.snapshot = replace(self.snapshot, targets=tuple(targets))
        self._persist_targets()
        self.snapshotChanged.emit(self.snapshot)

    def set_target_selected(self, hash_file, selected):
        """按归一化输入文件的稳定身份修改勾选，运行中冻结目标选择。"""

        if self.is_busy:
            return
        self.snapshot = replace(self.snapshot, targets=tuple(
            replace(item, selected=bool(selected)) if item.hash_file == hash_file else item
            for item in self.snapshot.targets))
        self._persist_targets()
        self.snapshotChanged.emit(self.snapshot)

    def clear_finished(self):
        """清空已跑出/已跑完的目标，返回条数。"""

        if self.is_busy:
            return 0
        kept = [item for item in self.snapshot.targets if item.status not in {"cracked", "exhausted"}]
        removed = len(self.snapshot.targets) - len(kept)
        self.snapshot = replace(self.snapshot, targets=tuple(kept))
        self._persist_targets()
        self.snapshotChanged.emit(self.snapshot)
        return removed

    # ---------------- worker 回调（主线程） ----------------

    def _on_progress(self, payload):
        snapshot = self.snapshot
        if snapshot.task_state in {CrackTaskState.IDLE.value, CrackTaskState.FAILED.value,
                                   CrackTaskState.STOPPING.value, CrackTaskState.PAUSED.value}:
            return
        if snapshot.task_state == CrackTaskState.STARTING.value:
            snapshot = replace(snapshot, task_state=CrackTaskState.RUNNING.value)
        now = time.monotonic()
        previous = snapshot.progress
        phase = str(payload.get("phase_id") or previous.phase_id)
        job_index = int(payload.get("job_index", previous.job_index) or 0)
        changed = phase != previous.phase_id or job_index != previous.job_index
        progress = CrackProgress() if changed else previous
        if changed:
            self._average_base = None
            self._speed_updated_at = None
        updates = {key: value for key, value in payload.items()
                   if key in CrackProgress.__dataclass_fields__ and value not in (None, "")}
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
        if 0 <= snapshot.current_index < len(targets):
            targets[snapshot.current_index] = replace(targets[snapshot.current_index], progress=progress,
                elapsed_seconds=active_time)
        self.snapshot = replace(snapshot, progress=progress, targets=tuple(targets))
        self._persist_targets()
        self.snapshotChanged.emit(self.snapshot)

    def target_elapsed(self, now=None):
        """当前目标的活动时长；暂停契约成立时扣除暂停区间。"""
        end = self._paused_at if self._paused_at is not None else (time.monotonic() if now is None else now)
        return max(0, end - self._target_started_at - self._paused_seconds)

    def _on_target_started(self, hash_file):
        targets = list(self.snapshot.targets)
        index = next((i for i, target in enumerate(targets) if target.hash_file == hash_file), -1)
        if index < 0:
            return
        self._target_started_at = time.monotonic()
        self._average_base = None
        self._speed_updated_at = None
        self._paused_at = None
        self._paused_seconds = 0.0
        progress = CrackProgress(title="准备跑包", detail="正在准备当前目标。")
        targets[index] = replace(targets[index], status="running", progress=progress, elapsed_seconds=0,
                                 result_file="", note="")
        self.snapshot = replace(self.snapshot, current_index=int(index), targets=tuple(targets),
                                progress=progress, started_at=self._target_started_at)
        self._persist_targets()
        self.snapshotChanged.emit(self.snapshot)

    def _on_target_done(self, payload):
        index = int(payload.get("index", -1))
        targets = list(self.snapshot.targets)
        if payload.get("hash_file"):
            index = next((i for i, target in enumerate(targets) if target.hash_file == payload["hash_file"]), -1)
        if not (0 <= index < len(targets)):
            return
        current = targets[index]
        cancelled = (payload.get("cancelled") or self.snapshot.task_state == "stopping"
                     or self._shutting_down)
        if current.status == "running" and self._target_started_at:
            current = replace(current, elapsed_seconds=self.target_elapsed())
        current = replace(current, progress=replace(current.progress, indeterminate=False))
        if payload.get("cracked"):
            auto_open = bool(self._last_options.get("auto_open_dir", True))
            try:
                output_file = self._write_password_file(current, str(payload.get("password", "")))
                if not output_file:
                    raise OSError("结果文件路径为空")
            except Exception as exc:
                self._write_failures += 1
                payload = dict(payload, cracked=False, error=f"结果文件保存失败：{exc}。请检查输出目录权限后重跑。")
        if payload.get("cracked"):
            targets[index] = replace(
                current, status="cracked", note="已跑出，见结果文件。",
                result_file=output_file,
            )
            self._found_passwords[current.hash_file] = str(payload.get("password", ""))
            display = current.ssid or Path(current.source).name
            self.snapshot = replace(
                self.snapshot, targets=tuple(targets),
                found_count=self.snapshot.found_count + 1,
                last_cracked_file=current.hash_file,
            )
            self._persist_targets()
            self.snapshotChanged.emit(self.snapshot)
            if auto_open and not cancelled and not self._state_error and self.snapshot.task_state != "stopping" and not self._shutting_down:
                self.resultDirectoryRequested.emit(str(Path(output_file).parent))
            if not cancelled and not self._state_error and self.snapshot.task_state != "stopping" and not self._shutting_down:
                self.passwordFound.emit(display, output_file, current.hash_file)
            self._found_passwords.pop(current.hash_file, None)
            if not cancelled and self.snapshot.task_state != "stopping" and not self._shutting_down:
                self.messageGenerated.emit(f"{display} 已跑出，密码已写入结果文件。", "success")
        elif cancelled and not payload.get("error"):
            targets[index] = replace(current, status="pending", note="已取消；存在有效检查点时可续跑。")
            self.snapshot = replace(self.snapshot, targets=tuple(targets))
            self._persist_targets()
            self.snapshotChanged.emit(self.snapshot)
        elif payload.get("error"):
            targets[index] = replace(current, status="failed", note=payload["error"])
            self.snapshot = replace(
                self.snapshot, targets=tuple(targets), last_error=str(payload["error"]),
            )
            self._persist_targets()
            self.snapshotChanged.emit(self.snapshot)
            self.messageGenerated.emit(f"{current.ssid or Path(current.source).name} 失败：{payload['error']}", "error")
        else:
            targets[index] = replace(current, status="exhausted", note="字典与掩码已跑完，未出结果。")
            self.snapshot = replace(self.snapshot, targets=tuple(targets))
            self._persist_targets()
            self.snapshotChanged.emit(self.snapshot)
            self.messageGenerated.emit(
                f"{current.ssid or Path(current.source).name} 已跑完，未出结果。", "warning")
        self.targetsChanged.emit()

    def _write_password_file(self, target, password):
        """把密码写入最终结果文件；失败抛出，由终局阻止后置动作。"""

        try:
            from modules.capture_services.openwrt.result_converter import (
                final_results_dir,
                safe_result_stem,
                unique_result_path,
            )
            root = CaptureSettingsManager.normalized_output_dir(
                (self._last_options or {}).get("output_dir", ""))
            directory = final_results_dir(root)
            stem = safe_result_stem(target.ssid or Path(target.source).stem, "")
            path = unique_result_path(directory, f"{stem}-crack", ".txt")
            clean = str(password or "")
            if "\r" in clean or "\n" in clean:
                raise ValueError("密码含换行，无法保存为单行结果。")
            fields = [str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")
                      for value in (target.ssid, target.source)]
            path.write_text(f"{fields[0]}\t{fields[1]}\t{clean}\n", encoding="utf-8")
            return str(path)
        except OSError as exc:
            raise OSError("无法写入跑包结果目录，请检查路径与权限") from exc

    def _on_queue_done(self, payload):
        options = self._last_options
        cancelled = bool(payload.get("cancelled", False)) or self.snapshot.task_state == "stopping" or self._shutting_down
        failed = int(payload.get("failed", 0)) + self._write_failures + bool(self._state_error)
        cracked = max(0, int(payload.get("cracked", 0)) - self._write_failures)
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        final = CrackTaskState.FAILED if failed else CrackTaskState.IDLE
        self.snapshot = replace(
            self.snapshot, task_state=final.value,
            progress=replace(self.snapshot.progress, indeterminate=False), started_at=0.0,
            last_error=str(self._state_error or payload.get("error") or self.snapshot.last_error),
        )
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()
        if payload.get("error"):
            self.messageGenerated.emit(str(payload["error"]), "error")
        cancelled = cancelled or self._shutting_down
        if not cancelled:
            summary = f"跑包结束：跑出 {cracked} 个，失败 {failed} 个。"
            self.messageGenerated.emit(summary, "success" if cracked else "warning")
            self.taskFinishedNotice.emit("跑包结果", summary + "\n密码见各目标结果文件。")
            # 终局订阅者可能打开嵌套事件循环；退出或新任务已接管时不再执行旧动作。
            if (not failed and not self._shutting_down and not self.is_busy and self._worker is None
                    and self._last_options is options):
                self._run_after_action()
        else:
            self.messageGenerated.emit("跑包已停止；已有检查点保留。" if not failed else "停止期间发生错误，请检查错误信息。", "error" if failed else "info")

    def _run_after_action(self):
        """队列自然跑完后执行预设电源动作；取消不执行，结果文件已先落盘。

        关机给 60 秒倒计时（可 shutdown /a 取消）；睡眠/休眠立即执行。
        失败只播报，不推翻跑包结论。
        """

        action = str((self._last_options or {}).get("after_action", "none") or "none")
        if action not in {"sleep", "hibernate", "shutdown"}:
            return
        self._start_background("power", (action,))

    def shutdown(self):
        """应用退出时请求取消；运行时等 activityChanged 确认清理完成。"""

        self._shutting_down = True
        self.stop_async()


class _CrackQueueWorker(QObject):
    """队列编排器：逐个目标起 HashcatRunner，串行、可取消。"""

    progress = Signal(dict)
    message = Signal(str, str)
    targetStarted = Signal(str)
    targetDone = Signal(dict)
    queueDone = Signal(dict)

    def __init__(self, service, exe, indexes, dictionaries, mask, options, parent=None):
        super().__init__(parent)
        self._service = service
        self._exe = exe
        self._indexes = list(indexes)
        self._targets = tuple(service.snapshot.targets[index] for index in indexes)
        self._dictionaries = list(dictionaries)
        self._mask = mask
        self._options = dict(options)
        service._last_options = dict(options)
        self._cancel = Event()
        self._runner = None
        self._thread = None
        self._cracked = 0
        self._failed = 0

    def start(self):
        """在守护线程中串行执行队列；QObject 本体留在主线程收信号。"""

        self._thread = Thread(target=self._run_queue, daemon=True, name="WinBoxCrackQueue")
        self._thread.start()

    def runner_request_pause(self, paused):
        runner = self._runner
        if runner is not None:
            runner.request_pause(paused)

    def runner_request_stop(self):
        self._cancel.set()
        runner = self._runner
        if runner is not None:
            runner.request_stop()

    def _run_queue(self):
        index = -1
        error = ""
        try:
            if self._dictionaries:
                from .dictionary_sources import resolve_dictionary_sources
                self._dictionaries = resolve_dictionary_sources(self._dictionaries, self._cancel)
            for position, index in enumerate(self._indexes):
                if self._cancel.is_set():
                    break
                target = self._targets[position]
                self.targetStarted.emit(target.hash_file)
                self.message.emit(f"开始第 {position + 1}/{len(self._indexes)} 个：{target.ssid or Path(target.source).name}。", "info")
                plan = self._build_plan(target, index)
                runner_type = NativeCpuRunner if plan.cpu_only else HashcatRunner
                runner = runner_type(plan, self.progress.emit, self.message.emit)
                self._runner = runner
                # 队列已经在后台线程，直接执行并取返回值，不再依赖无事件循环的 Qt 完成回调。
                if self._cancel.is_set():
                    runner.request_stop()
                box = runner.run()
                self._runner = None
                if box.get("cracked"):
                    self._cracked += 1
                if box.get("error"):
                    self._failed += 1
                if box.get("cancelled"):
                    self._cancel.set()
                self.targetDone.emit(dict(box, index=index, hash_file=target.hash_file, cancelled=self._cancel.is_set()))
                if self._cancel.is_set() or box.get("error"):
                    remaining = len(self._indexes) - position - 1
                    if box.get("error") and remaining and not self._cancel.is_set():
                        self.message.emit(f"队列遇错已停止，剩余 {remaining} 个目标尚未开始。请先解决上述错误。", "warning")
                    break
        except InterruptedError:
            self._cancel.set()
            if index >= 0:
                self.targetDone.emit({"index": index, "hash_file": target.hash_file, "cancelled": True})
        except Exception as exc:
            logging.getLogger(__name__).exception("Crack queue execution failed")
            error = f"跑包队列失败：{type(exc).__name__}: {exc}。请检查任务配置后重试。"
            self._failed += 1
            if index >= 0:
                self.targetDone.emit({"index": index, "hash_file": target.hash_file, "error": error})
        finally:
            self._runner = None
            self._service = None
            self.queueDone.emit({
                "cancelled": self._cancel.is_set(),
                "failed": self._failed,
                "cracked": self._cracked,
                "error": error,
            })

    def _build_plan(self, target, index):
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
            dictionaries=tuple(self._dictionaries),
            dictionary_cache=self._service.work_dir() / "dictionary-cache",
            mask=str(self._mask or ""),
            device_ids=device_ids,
            workload=workload,
            cpu_threads=cpu_threads,
            cpu_only=cpu_only,
            session_name=f"wb-{identity}",
            session_dir=session_dir,
            potfile=session_dir / "hashcat.potfile",
        )


__all__ = ["CrackService"]
