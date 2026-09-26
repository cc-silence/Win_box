"""hashcat 会话执行器：后台线程跑包，支持暂停、继续与取消。"""

import re
import hashlib
import logging
import os
import subprocess
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Tuple

from modules.platform_services.runtime import is_windows, subprocess_creationflags
from modules.platform_services.process_capture import capture_process
from modules.platform_services.console_process import ConsoleProcess
from .device_probe import runtime_error_hint
from .crack_logging import FailureDiagnostic
from .progress_metrics import parse_speed, format_speed, normalize_eta
from .dictionary_completion import DictionaryCompletion
from .dictionary_availability import DictionarySourceUnavailable, source_call, path_key
from .gpu_backend import backend_arguments, cuda_initialization_error, cuda_failure_exit, cuda_fallback_forbidden


_STATUS_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z.*#0-9 ]*?)\.*:\s*(.*)$")


@dataclass
class HashcatPlan:
    """一次目标的跑包计划：字典按序逐个跑，可选掩码收尾。

    dictionaries 是按序冻结的文本或压缩包绝对路径；mask 为空跳过掩码；device_ids 为空
    表示自动（hashcat 自选，通常优先 GPU）；workload 取 1-4。
    """

    exe: str = ""
    hash_file: str = ""
    mode: str = "22000"
    dictionaries: Tuple[str, ...] = ()
    mask: str = ""
    device_ids: Tuple[str, ...] = ()
    workload: int = 3
    cpu_threads: int = 0
    cpu_only: bool = False
    session_name: str = "wb-t000"
    session_dir: Path = field(default_factory=Path)
    potfile: Path = field(default_factory=Path)
    dictionary_cache: Path = None
    devices: Tuple = ()
    eta_stats: dict = field(default_factory=dict, repr=False)
    eta_scope: str = "当前信号的全部已选预设"
    skipped_sources: dict = field(default_factory=dict, repr=False)
    completion_callback: object = field(default=None, repr=False)
    use_cuda: bool = False
    gpu_policy: object = field(default=None, repr=False)
    selected_job: int = 0
    ssid_candidate: bytes = field(default=b"", repr=False)
    continuous_dictionaries: bool = False

    def skip_source(self, error):
        """同一路径只记录一次来源故障，供整轮队列汇总。"""
        self.skipped_sources[path_key(error.path)] = str(error)

    def dictionary_name(self, kind, payload, index):
        """返回命中来源名称；压缩成员保留包名及完整包内相对路径。"""
        if index == -1:
            return "信号名称"
        if kind == "mask":
            return "掩码"
        from .dictionary_sources import ARCHIVE_SUFFIXES
        source = Path(self.dictionaries[index - 1])
        if source.suffix.lower() in ARCHIVE_SUFFIXES:
            cache = self.dictionary_cache if self.dictionary_cache is not None else self.session_dir / "dictionary-cache"
            member = Path(payload).relative_to(cache).parts[1:]
            return source.name + " / " + "/".join(member)
        return source.name

    def iter_jobs(self, cancel, progress):
        """共享 CPU/GPU 的惰性来源计划；取消在解压及成员边界生效，掩码最后执行。"""
        from .dictionary_sources import iter_dictionary_jobs
        if self.selected_job == -1:
            from .ssid_candidate import dictionary_for_plan
            path = dictionary_for_plan(self)
            yield "dict", path, -1, "信号名称（单条候选）", (path_key(path), "")
            return
        cache = self.dictionary_cache if self.dictionary_cache is not None else self.session_dir / "dictionary-cache"
        sources = (self.dictionaries[self.selected_job - 1:self.selected_job]
                   if self.selected_job else self.dictionaries)
        for path, index, label, provenance in iter_dictionary_jobs(
                sources, cache, cancel, progress, None if self.selected_job else self.skip_source):
            if self.selected_job:
                index = self.selected_job
                label = f"字典 {index}/{len(self.dictionaries)}（{Path(path).name}）"
            yield "dict", path, index, label, provenance
        if cancel.is_set():
            raise InterruptedError("字典准备已取消。")
        if self.mask and self.selected_job in (0, len(self.dictionaries) + 1):
            index = len(self.dictionaries) + 1
            yield "mask", self.mask, index, f"掩码 {index}/{index}（{self.mask}）", None


class HashcatRunner:
    """由队列所属后台线程同步执行单个目标的字典+掩码计划。

    回调 progress_callback(dict) 携带 title/current/total/speed/detail；message_callback
    携带 (text, level)，绝不含密码；run 返回结果字典，password 只在内存中传递一次。暂停走 stdin
    的 p/r；正常停止等待检查点退出，超时才回退到普通退出和有界强制清理。
    """

    STARTUP_TIMEOUT = 120
    EXIT_TIMEOUT = 8
    CHECKPOINT_TIMEOUT = 60
    KILL_TIMEOUT = 10
    SUPPORTS_PAUSE = True

    def __init__(self, plan, progress_callback=None, message_callback=None):
        self.plan = plan
        self._progress = progress_callback or (lambda _payload: None)
        self._message = message_callback or (lambda _text, _level: None)
        self._stop_event = Event()
        self._pause_event = Event()
        self._process_finished = Event()
        self._process = None
        self._pump = None
        self._pump_stop = Event()
        self._diagnostic = FailureDiagnostic()
        self._backend_diagnostic_paths = []
        self._forced_stop = False
        self._pause_pending = None
        self._runtime_devices = {}
        self._dictionary_stats = {}
        self._recovering = False
        self._recovery_inhibited = False
        self._last_valid_status = {}
        self._thermal_abort = False
        self.error_scope = "target"
        self.retry_allowed = True
        self._password_encoded = False
        self._ssid_pending = bool(plan.ssid_candidate and plan.dictionaries and plan.selected_job in (0, 1))

    def close(self):
        """统一恢复入口确认本次进程和输出线程已回收。"""
        self._cleanup_process()

    def request_pause(self, paused):
        """请求暂停/继续；不把发出交互键视为检查点已经保存。"""

        if self._stop_event.is_set() or self._recovering or self._pause_pending is not None:
            return False
        self._pause_pending = (bool(paused), time.monotonic())
        if not self._write_stdin("p" if paused else "r"):
            self._pause_pending = None
            return False
        self._recovery_inhibited = True
        if not paused:
            # 暂停期间不计入静默；继续请求仍须等待 Running 确认。
            self._last_activity = time.monotonic()
        return True

    def pause_target_finished(self):
        """Process completion is distinct from result-query and storage completion."""
        process = self._process
        return self._process_finished.is_set() or (process is not None and process.poll() is not None)

    def request_stop(self):
        """由输出监督循环完成检查点退出；暂停确认状态不能提前清除。"""

        self._stop_event.set()

    def run(self):
        """按字典顺序执行，跑出即停；取消保留现场以便同会话续跑。"""

        result = {}
        original_progress = self._progress
        try:
            Path(self.plan.hash_file).stat()
            if self.plan.gpu_policy is not None and not self.plan.cpu_only:
                self.plan.gpu_policy.prepare(self.plan.exe, self._stop_event, self._message)
                self.plan.gpu_policy.bind(self.plan)
                self._message(f"实际 GPU 后端：{'CUDA' if self.plan.use_cuda else 'OpenCL'}；"
                              f"设备编号：{', '.join(self.plan.device_ids)}。", "info")
            result = self._execute_plan()
        except InterruptedError:
            result = {"cracked": False, "cancelled": True, "error": ""}
        except Exception as exc:
            logging.getLogger(__name__).exception("Hashcat execution failed")
            result = {"cracked": False, "password": "", "exhausted": False, "error": str(exc)}
        finally:
            self._progress = original_progress
            try:
                self._cleanup_process()
            except Exception as exc:
                previous = result.get("error", "")
                result = {"cracked": False, "error": f"{previous} 清理 hashcat 失败：{exc}".strip(),
                          "retry_allowed": False}
        if result.get("error"):
            result["error_scope"] = self.error_scope
            if self._thermal_abort or not self.retry_allowed:
                result["retry_allowed"] = False
            self._diagnostic.append(result["error"])
            try:
                path = self._diagnostic.save()
                result["diagnostic_path"] = str(path)
                result["error"] += f"\n失败诊断：{path}"
            except OSError as exc:
                result.pop("error_code", None)
                result["error"] += f"\n失败诊断未能保存：{exc}"
        if self._backend_diagnostic_paths:
            result["diagnostic_paths"] = tuple(self._backend_diagnostic_paths)
        return result

    def _execute_plan(self):
        plan = self.plan
        if not plan.dictionaries and not plan.mask and plan.selected_job != -1:
            return {"cracked": False, "password": "", "exhausted": False, "error": "没有可用的字典或掩码。"}
        total = len(plan.dictionaries) + bool(plan.mask)
        self._job_total = total
        from .remaining_time import RemainingTime
        ledger = RemainingTime(plan, self._progress, self._stop_event)
        self.error_scope = "job"
        ledger.prepare()
        self._progress = ledger.progress
        for kind, payload, position, job_text, provenance in plan.iter_jobs(self._stop_event, self._progress):
            ledger.begin(position, provenance)
            self._job_index = position
            self._job_total = len(plan.dictionaries) if kind == "dict" else total
            self._pause_pending = None
            self._pause_event.clear()
            if self._stop_event.is_set():
                return {"cracked": False, "cancelled": True, "error": ""}
            try:
                outcome = self._run_with_backend(kind, payload, job_text, provenance)
            except DictionarySourceUnavailable as exc:
                if plan.selected_job:
                    raise
                plan.skip_source(exc)
                continue
            if outcome.get("cracked"):
                from .ssid_candidate import result_password
                outcome["found_dictionary"] = (
                    "信号名称" if self._ssid_pending and outcome.get("password") == result_password(plan.ssid_candidate)
                    else plan.dictionary_name(kind, payload, position))
            if outcome.get("error") and not getattr(self, "_status_seen", False):
                self.error_scope = "target"
            if outcome.get("cracked") or outcome.get("error") or outcome.get("cancelled") or self._stop_event.is_set():
                return outcome
            if not outcome.get("skipped"):
                self._ssid_pending = False
            ledger.completed()
            if plan.selected_job:
                return dict(outcome, exhausted=True)
        if self._stop_event.is_set():
            return {"cracked": False, "cancelled": True, "exhausted": False, "error": ""}
        if not plan.skipped_sources:
            ledger.finished()
        return {"cracked": False, "password": "", "exhausted": not plan.skipped_sources,
                "incomplete": bool(plan.skipped_sources), "error": ""}

    def _run_with_backend(self, kind, payload, job_text, provenance):
        """保持同一工作单元及任务槽；旧进程已清理后才允许一次后端切换。"""
        outcome = self._run_single(kind, payload, job_text, provenance)
        policy = self.plan.gpu_policy
        if (policy is None or not policy.use_cuda or outcome.get("error_code") != "cuda_initialization"
                or outcome.get("cancelled") or self._stop_event.is_set()):
            return outcome
        self._diagnostic.append(outcome["error"])
        path = self._diagnostic.save()
        self._backend_diagnostic_paths.append(str(path))
        reason = outcome["error"] + f"\nCUDA 失败诊断：{path}"
        policy.fallback(self.plan.exe, self._stop_event, self._message, reason)
        policy.bind(self.plan)
        if self._stop_event.is_set():
            raise InterruptedError()
        self._runtime_devices.clear()
        self._progress({"event": "backend_changed", "phase_id": "opencl:startup", "target_eta": "估算中",
                        "title": "正在使用 OpenCL 重跑当前工作单元", "detail": reason, "current": 0, "total": 0})
        if self._stop_event.is_set():
            raise InterruptedError()
        outcome = self._run_single(kind, payload, job_text, provenance)
        if outcome.get("error"):
            outcome = dict(outcome, error=reason + "\nOpenCL 回退失败：" + outcome["error"])
        else:
            if not outcome.get("cancelled"):
                self._message(f"OpenCL 回退执行完成；CUDA 原始诊断保留：{path}。本次后续目标继续使用 OpenCL。", "info")
        return outcome

    def _run_single(self, kind, payload, job_text, provenance):
        plan = self.plan
        completion = DictionaryCompletion(plan, provenance) if kind == "dict" and plan.selected_job != -1 else None
        if completion is not None and completion.exists():
            self._message(f"已跳过当前目标已跑完的{job_text}", "info")
            return {"cracked": False, "exhausted": True, "error": "", "skipped": True}
        mode_flag = "2500" if plan.mode == "2500" else "22000"
        # 已保存会话绑定输入版本及执行策略，字典改动后不能沿用旧偏移。
        inputs = [Path(plan.exe), Path(plan.hash_file)]
        candidate_path = ""
        if kind in {"dict", "dicts"}:
            dictionary_paths = tuple(payload) if kind == "dicts" else (payload,)
            inputs.extend(Path(path) for path in dictionary_paths)
            if self._ssid_pending:
                from .ssid_candidate import dictionary_for_plan
                candidate_path = dictionary_for_plan(plan)
                inputs.append(Path(candidate_path))
        def input_stamp(path):
            source = ((kind == "dict" and path == Path(payload) and not provenance[1])
                      or (kind == "dicts" and path in tuple(Path(p) for p in payload)))
            self.error_scope = "job" if source else "target"
            stamp = source_call(path, path.stat) if source else path.stat()
            return str(path.resolve()), stamp.st_size, stamp.st_mtime_ns
        stamps = tuple(input_stamp(path) for path in inputs)
        self.error_scope = "job"
        job_key = hashlib.sha256(repr(("backend-policy-3", kind, payload, stamps, plan.mode,
                                      plan.cpu_only, plan.device_ids, plan.cpu_threads, plan.workload,
                                      plan.use_cuda, tuple((d.device_id, d.pci_address, d.vendor, d.name) for d in plan.devices))).encode("utf-8")).hexdigest()[:16]
        restore_file = plan.session_dir / f"{plan.session_name}-{job_key}.restore"
        completed_file = restore_file.with_suffix(".exhausted")
        if completed_file.is_file() and plan.selected_job != -1:
            if completed_file.stat().st_size != len(job_key) or completed_file.read_text(encoding="ascii") != job_key:
                raise ValueError(f"字典完成记录无效：{completed_file}，请检查会话文件。")
            # 旧版已落盘的穷尽记录仍可在精确匹配时迁入稳定记录。
            if completion is not None:
                if self._stop_event.is_set():
                    raise InterruptedError()
                self.retry_allowed = False
                completion.commit()
                self.retry_allowed = True
            return {"cracked": False, "exhausted": True, "error": "", "skipped": True}
        self._message(f"当前{job_text}", "info")
        self._job_phase = job_key
        self._dictionary_stats = {}
        args = [
            plan.exe, "--session", f"{plan.session_name}-{job_key}",
            "--restore-file-path", str(restore_file),
            "--potfile-path", str(plan.potfile),
            *self._status_arguments(), "--logfile-disable", *self._output_arguments(),
            "--workload-profile", str(max(1, min(int(plan.workload or 3), 4))),
            "-m", mode_flag,
            plan.hash_file,
        ]
        args.extend(backend_arguments(plan.use_cuda, cpu_only=plan.cpu_only, device_ids=plan.device_ids))
        if kind in {"dict", "dicts"}:
            # 同一进程先读单条名称再读字典，避免重复初始化设备或复制大字典。
            args.extend(["-a", "0", *([candidate_path] if candidate_path else []), *dictionary_paths])
            # 名称尝试实际跑 ssid- 临时文件，进度只显示友好名，不暴露内部文件名。
            title = (job_text if kind == "dicts" else
                     f"字典：{job_text if plan.selected_job == -1 else Path(payload).name}")
        else:
            args.extend(["-a", "3", payload])
            title = f"掩码：{payload}"
        resuming = restore_file.exists()
        existing_checkpoints = any(plan.session_dir.glob(f"{plan.session_name}-*.restore*"))
        if resuming:
            if not restore_file.is_file() or restore_file.stat().st_size == 0:
                raise ValueError(f"恢复文件无效：{restore_file}，请检查会话文件。")
            args = [plan.exe, "--session", f"{plan.session_name}-{job_key}",
                    "--restore-file-path", str(restore_file), "--restore"]
        if self._stop_event.is_set():
            return {"cracked": False, "cancelled": True, "error": ""}
        self._before_launch(f"{plan.session_name}-{job_key}", resuming)
        if kind == "dicts":
            for path in dictionary_paths:
                with source_call(path, Path(path).open, "rb") as stream:
                    source_call(path, stream.read, 1)
        if kind == "dict":
            if not provenance[1]:
                with source_call(payload, Path(payload).open, "rb") as stream:
                    source_call(payload, stream.read, 1)
            else:
                with Path(payload).open("rb") as stream:
                    stream.read(1)
        self._process_finished.clear()
        try:
            console_options = {"columns": 8192} if plan.continuous_dictionaries else {}
            self._process = ConsoleProcess(args, cwd=str(Path(plan.exe).parent), **console_options) if is_windows() else subprocess.Popen(
                [str(item) for item in args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=subprocess_creationflags(),
                # hashcat 用相对路径找 OpenCL/ 与 modules/，必须以其所在目录启动；
                # 会话与 potfile 均用绝对路径，不受工作目录影响。
                cwd=str(Path(plan.exe).parent),
            )
        except OSError as exc:
            return {"cracked": False, "password": "", "exhausted": False, "error": f"hashcat 启动失败：{exc}"}
        self._limit_cpu(plan, self._process)
        self._process_launched(resuming)
        self._progress({"title": title, "detail": "hashcat 已启动，等待状态输出。",
                            "phase_id": job_key + ":startup",
                            "job_text": job_text, "job_index": self._job_index,
                            "job_total": self._job_total, "indeterminate": True})
        self._recent_lines = deque(maxlen=200)
        timeout_error = self._drain(title, job_text)
        pid = getattr(self._process, "pid", None)
        code = self._wait_exit()
        self._cleanup_process()
        self._progress({"event": "execution_finished", "phase_id": job_key + ":finalize"})
        current_stamps = tuple(input_stamp(path) for path in inputs)
        if current_stamps != stamps:
            raise ValueError("输入或字典在运行期间发生变化；旧检查点不会用于新版本，请重新开始。")
        self.error_scope = "job"
        if self._stop_event.is_set():
            available = restore_file.is_file() and restore_file.stat().st_size > 0
            self._message("已保留引擎恢复文件，下次从安全检查点继续。" if available else
                          "当前字典没有可用恢复文件；下次需从该字典起点开始，此前已穷尽字典会跳过。", "info")
            return {"cracked": False, "cancelled": True, "error": ""}
        fault = getattr(self, "_gpu_fault", "") if not plan.cpu_only else ""
        if fault and code not in (0, 1):
            # The process may have written a checkpoint before its first status line.
            existing_checkpoints = existing_checkpoints or any(
                plan.session_dir.glob(f"{plan.session_name}-*.restore*"))
            return {"cracked": False, "exhausted": False, "retry_allowed": False,
                    "error_code": fault,
                    "can_reduce_batch": fault == "gpu_memory" and not self._compute_seen and not existing_checkpoints,
                    "error": f"GPU 执行已停止（{code}）。{self._error_hint()}"}
        if cuda_failure_exit(code) and plan.use_cuda and cuda_initialization_error(
                self._cuda_init_error) and not self._cuda_fallback_blocked and not self._thermal_abort:
            return {"cracked": False, "error_code": "cuda_initialization",
                    "error": f"hashcat CUDA 初始化失败（{code}）。{self._cuda_init_error}\n{self._error_hint()}"}
        if self._runtime_fault and code not in (0, 1):
            return {"cracked": False, "error": f"hashcat 异常退出（{code}）。{self._error_hint()}"}
        if timeout_error and not self._runtime_fault and (self._forced_stop or code == 2):
            available = restore_file.is_file() and restore_file.stat().st_size > 0
            checkpoint = f"检查点已保留：{restore_file}" if available else "没有有效恢复文件；此前已完成字典记录保留。"
            detail = (f"{timeout_error}\n最后有效状态：{self._last_valid_status}；PID={pid}；退出码={code}。\n"
                      f"{checkpoint}" + (" 本次强制结束，仅可沿用已有安全点。" if self._forced_stop else ""))
            return {"cracked": False, "exhausted": False, "error": detail,
                    **({"error_code": "status_timeout"} if self._status_timeout else {}),
                    "checkpoint_available": available, "forced_stop": self._forced_stop,
                    "last_valid_status": dict(self._last_valid_status), "pid": pid, "exit_code": code}
        if timeout_error and self._runtime_fault:
            return {"cracked": False, "error": timeout_error + "\n" + self._error_hint()}
        if code not in (0, 1):
            if kind == "dict" and not provenance[1]:
                with source_call(payload, Path(payload).open, "rb") as stream:
                    source_call(payload, stream.read, 1)
            return {"cracked": False, "password": "", "exhausted": False,
                    "error": f"hashcat 异常退出（{code}）。{self._error_hint()}"}
        cracked, password = self._query_show(mode_flag)
        if cracked:
            return {"cracked": True, "password": password, "exhausted": False, "error": "",
                    "password_encoded": self._password_encoded}
        if code == 0:
            raise RuntimeError("hashcat 报告已跑出，但结果查询为空。请检查 potfile 与会话文件后重试。")
        # 只有正常穷尽且结果查询成功才提交；不能把强杀退出码或 GUI 百分比当成完成。
        if self._stop_event.is_set():
            raise InterruptedError()
        if plan.selected_job == -1:
            return {"cracked": False, "exhausted": True, "error": ""}
        self._confirm_exhausted()
        if completion is not None:
            self.retry_allowed = False
            completion.commit()
            self.retry_allowed = True
            return {"cracked": False, "password": "", "exhausted": True, "error": ""}
        temporary = completed_file.with_suffix(".tmp")
        self.retry_allowed = False
        try:
            with temporary.open("w", encoding="ascii") as saved:
                saved.write(job_key)
                saved.flush()
                os.fsync(saved.fileno())
            temporary.replace(completed_file)
        finally:
            temporary.unlink(missing_ok=True)
        self.retry_allowed = True
        return {"cracked": False, "password": "", "exhausted": True, "error": ""}

    def _status_arguments(self):
        return ["--status", "--status-timer", "2"]

    def _before_launch(self, session_name, resuming):
        pass

    def _process_launched(self, resuming):
        pass

    def _confirm_exhausted(self):
        pass

    @staticmethod
    def _limit_cpu(plan, process):
        """纯 CPU 且限制线程数时，用亲和掩码只留前 N 个核心。

        hashcat 自身没有线程数开关；N 档即前 N 核掩码，0 表示自动全核。
        失败不阻断任务，只是不限核。
        """

        try:
            threads = max(0, int(plan.cpu_threads or 0))
        except (TypeError, ValueError):
            return
        if not plan.cpu_only or threads <= 0 or threads >= 64 or process is None:
            return
        try:
            import ctypes

            ctypes.windll.kernel32.SetProcessAffinityMask(
                int(process._handle), (1 << threads) - 1)
        except (OSError, AttributeError, ValueError):
            pass

    def _error_hint(self):
        """优先解释已知运行时缺失，保留完整诊断行，不截断平台名称。"""

        lines = [line for line in (self._recent_lines or ()) if line.strip()]
        if not lines:
            return ""
        text = "\n".join(lines)
        hint = runtime_error_hint(text, cpu_only=bool(self.plan and self.plan.cpu_only))
        if hint:
            return hint + "\n原始诊断：\n" + text.strip()
        for line in reversed(lines):
            lowered = line.lower()
            if any(key in lowered for key in ("rtc library", "cuda toolkit", "falling back")):
                continue
            if any(key in lowered for key in (
                    "error", "fail", "attention", "no opencl", "no cuda",
                    "no hip", "compatible platform", "denied", "cannot", "unable")):
                return line.strip() if len(lines) == 1 else line.strip() + "\n原始诊断：\n" + text.strip()
        return "请核对以下最近诊断中的退出原因。\n" + text.strip()

    def _drain(self, title, job_text=""):
        """泵线程读输出，主循环带超时取行；readline 永不卡死取消。

        之前版本主线程直调阻塞 readline，hashcat 在驱动层卡住时进度、
        暂停、取消全部假死（一直“准备跑包”/“正在停止”）。现泵线程只负责
        搬行，主循环 0.2 秒轮询，随时响应停止。
        """

        import queue
        from threading import Thread

        assert self._process is not None and self._process.stdout is not None
        stream = self._process.stdout
        box: queue.Queue = queue.Queue(maxsize=32)
        self._pump_stop.clear()

        def put(value):
            while not self._pump_stop.is_set():
                try:
                    box.put(value, timeout=0.2)
                    return
                except queue.Full:
                    continue

        def pump():
            try:
                for raw in iter(lambda: stream.read1(4096), b""):
                    if self._pump_stop.is_set():
                        continue
                    put(raw)
            except (OSError, ValueError) as exc:
                put(exc)
            finally:
                put(None)

        worker = Thread(target=pump, daemon=True, name="WinBoxHashcatPump")
        self._pump = worker
        worker.start()
        self._block = {}
        self._job_text = job_text
        self._last_emit = 0.0
        self._last_activity = time.monotonic()
        self._last_bytes = self._last_activity
        self._running_status = False
        self._compute_seen = False
        self._last_valid_status = {}
        self._runtime_fault = False
        self._gpu_fault = ""
        self._thermal_abort = False
        self._cuda_init_error = ""
        self._cuda_fallback_blocked = False
        self._phase = "等待启动输出"
        self._preparation_mark = None
        self._status_seen = False
        from .output_protocol import HashcatOutputProtocol
        protocol = HashcatOutputProtocol(lambda line: self._parse_status_line(line, title),
                                         lambda phase, mark, percent: self._preparing(title, phase, mark, percent))
        self._output_protocol = protocol
        stopping_at = None
        stop_timeout = self.EXIT_TIMEOUT
        checkpoint_stop = False
        checkpoint_sent = False
        resume_sent = False
        timeout_error = ""
        protocol_failed = False
        self._status_timeout = False

        def begin_recovery(reason, status_timeout=False):
            """监督故障统一先请求 q，排空并清理后由外层决定重试。"""
            nonlocal stopping_at, timeout_error
            now = time.monotonic()
            timeout_error = (f"{reason}\n监督诊断：阶段={self._phase}；"
                f"距有效状态={max(0, now - self._last_activity):.3f}s；"
                f"距输出字节={max(0, now - self._last_bytes):.3f}s；"
                f"已解析行={protocol.line_count}；待解析字符={len(protocol.buffer)}；"
                f"待解析控制码={len(protocol.escape)}；长行截断={protocol.truncated}。")
            self._status_timeout = status_timeout
            self._recovering = True
            stopping_at = now
            self._write_stdin("q")
            self._progress({"event": "retry", "phase_id": self._job_phase + ":recovery",
                            "title": "执行异常，正在保存检查点", "detail": timeout_error})
        while True:
            if self._stop_event.is_set() and stopping_at is None:
                stopping_at = time.monotonic()
                checkpoint_stop = self._status_seen or self._pause_event.is_set() or self._pause_pending is not None
                if checkpoint_stop:
                    stop_timeout = self.CHECKPOINT_TIMEOUT
                    self._message("正在等待引擎保存安全检查点后停止；暂停中的引擎会短暂继续以完成保存。", "info")
                else:
                    self._write_stdin("q")
            if checkpoint_stop and not checkpoint_sent:
                if self._pause_event.is_set() and not resume_sent:
                    resume_sent = self._write_stdin("r")
                    if resume_sent:
                        self._pause_pending = (False, time.monotonic())
                elif not self._pause_event.is_set() and self._pause_pending is None and self._running_status:
                    checkpoint_sent = self._write_stdin("c")
            if checkpoint_stop and time.monotonic() - stopping_at >= stop_timeout:
                self._message("等待检查点超时，正在停止引擎；保留最近的安全检查点，下次可能重算部分内容，不跳过未确认进度。", "warning")
                self._write_stdin("q")
                checkpoint_stop = False
                stop_timeout = self.EXIT_TIMEOUT
                stopping_at = time.monotonic()
            if stopping_at is not None and not self._forced_stop and time.monotonic() - stopping_at >= stop_timeout:
                self._process.kill()
                self._process.wait(timeout=self.KILL_TIMEOUT)
                self._forced_stop = True
            if stopping_at is not None and time.monotonic() - stopping_at >= stop_timeout + self.KILL_TIMEOUT + 2:
                raise TimeoutError("停止后输出通道未关闭，请检查本次进程与终端清理。")
            if self._process.poll() is not None and hasattr(self._process, "close_console"):
                self._process.close_console()
            if self._pause_pending is not None and time.monotonic() - self._pause_pending[1] >= 10:
                self._pause_pending = None
                self._progress({"pause_error": "引擎未确认暂停/继续，请查看状态或取消任务。"})
            try:
                item = box.get(timeout=0.2)
            except queue.Empty:
                now = time.monotonic()
                if (stopping_at is None and not self._stop_event.is_set() and not self._pause_event.is_set()
                        and self._pause_pending is None and now - self._last_activity >= self.STARTUP_TIMEOUT):
                    reason = (f"hashcat 在“{self._phase}”阶段连续 {self.STARTUP_TIMEOUT} 秒未报告新状态。"
                              "无法仅凭无输出判断驱动故障；请检查字典存储、计算设备及最近诊断。")
                    silent_running = (self._running_status and self._phase == "运行" and not self._runtime_fault
                                      and not self._recovery_inhibited and now - self._last_bytes >= self.STARTUP_TIMEOUT)
                    begin_recovery(reason, silent_running)
                continue
            if item is None:
                if not protocol_failed:
                    protocol.finish()
                if self._block:
                    self._maybe_emit(title, force=True)
                return timeout_error
            if isinstance(item, Exception):
                if stopping_at is None:
                    begin_recovery(f"读取 hashcat 输出失败：{type(item).__name__}。")
                continue
            self._last_bytes = time.monotonic()
            if not protocol_failed:
                try:
                    protocol.feed(item)
                except Exception as exc:
                    protocol_failed = True
                    if stopping_at is None:
                        begin_recovery(f"输出解析失败：{type(exc).__name__}；请检查输出诊断。")
            if (stopping_at is None and not self._stop_event.is_set() and not self._pause_event.is_set()
                    and self._pause_pending is None
                    and time.monotonic() - self._last_activity >= self.STARTUP_TIMEOUT):
                begin_recovery("hashcat 输出字节仍在到达，但状态协议持续未识别；请检查输出诊断。")

    def _preparing(self, title, phase, mark, percent):
        """只有阶段变化或真实字节数增加才更新准备活动时间。"""
        previous = self._preparation_mark
        if previous is not None and previous[0] == phase and mark <= previous[1]:
            return
        self._preparation_mark = (phase, mark)
        self._phase = phase
        now = time.monotonic()
        self._last_activity = now
        if previous is not None and previous[0] == phase and now - self._last_emit < 0.5:
            return
        self._last_emit = now
        self._progress({"title": f"{title} · {phase}", "detail": f"{phase}，已读取 {mark} 字节。" if percent is not None else phase,
                        "phase_id": getattr(self, "_job_phase", "") + ":prepare:" + phase,
                        "counter_unit": "bytes",
                        "current": round(percent * 100) if percent is not None else 0,
                        "total": 10000 if percent is not None else 0, "indeterminate": percent is None,
                        "job_text": self._job_text, "job_index": self._job_index, "job_total": self._job_total})

    def _parse_status_line(self, line, title):
        self._diagnostic.append(line)
        from .gpu_faults import classify_gpu_fault
        gpu_fault = classify_gpu_fault(line)
        if gpu_fault and getattr(self, "_gpu_fault", "") != "gpu_device":
            self._gpu_fault = gpu_fault
        if cuda_initialization_error(line):
            self._cuda_init_error = line
        if cuda_fallback_forbidden(line):
            self._cuda_fallback_blocked = True
        if re.search(r"(?i)(?:temperature.*(?:abort|exceed)|aborted.*(?:temp|watchdog)|watchdog.*abort)", line):
            self._thermal_abort = True
        if re.search(r"(?i)(?:\berror\b|\bfailed\b|permission denied|access denied|corrupt|\bCRC\b|"
                     r"(?:CUDA|HIP|CL)_\w*ERROR|device.*(?:lost|unavailable|not found)|"
                     r"not enough.*memory|out of memory|insufficient.*memory|"
                     r"temperature.*(?:abort|limit|exceed)|aborted.*(?:temp|watchdog)|watchdog.*abort)", line):
            self._runtime_fault = True
        if re.match(r"\s*Dictionary cache (?:hit|built)\s*:", line, re.I):
            self._dictionary_stats["cache_hit"] = bool(re.search(r"cache hit", line, re.I))
        metadata = re.match(r"\s*(?:\*\s*)?(Words|Passwords|Bytes|Keyspace)\.*:\s*(\d+)\s*$", line, re.I)
        if metadata:
            key = "words" if metadata[1].lower() in {"words", "passwords"} else metadata[1].lower()
            self._dictionary_stats[key] = int(metadata[2])
        device = re.match(r"\s*\*\s*Device\s*#(\d+):\s*(.+?),\s*(\d+)\s*/\s*(\d+)\s*MB\b", line, re.I)
        if device:
            self._runtime_devices[str(int(device[1]))] = (device[2].strip(), float(device[4]))
        if line.strip() and not line.lstrip().startswith(("WPA*", "Candidates", "Hash.Target")):
            self._recent_lines.append(line[:4096])
        match = _STATUS_LINE_RE.match(line.strip())
        if match:
            key = match.group(1).strip().lower()
            if key == "status":
                self._running_status = match[2].strip().lower() == "running"
                self._compute_seen = self._compute_seen or self._running_status
            if key == "progress" and re.match(r"[1-9][0-9]*\s*/", match[2].strip()):
                self._compute_seen = True
            if key == "status" and match[2].strip().lower() in {"paused", "running"}:
                paused = match[2].strip().lower() == "paused"
                if not paused and (self._pause_pending is None or not self._pause_pending[0]):
                    self._recovery_inhibited = False
                if self._pause_pending is not None and self._pause_pending[0] == paused:
                    self._pause_pending = None
                if paused != self._pause_event.is_set():
                    self._pause_event.set() if paused else self._pause_event.clear()
                    self._progress({"paused": paused, "active_at": time.monotonic()})
            # 连续速度行先合并总速率；后续任一状态行即发布，不等空行或下一秒。
            if not key.startswith("speed") and any(k.lower().startswith("speed") for k in self._block):
                self._maybe_emit(title, force=True)
            if not (key in {"status", "progress"} or key.startswith(("speed", "candidates", "time.estimated", "hardware.mon"))):
                return
            self._block[match.group(1).strip()] = match.group(2).strip()
            if key in {"status", "progress"}:
                self._status_seen = True
                self._phase = "运行"
            if key in {"status", "progress"} or key.startswith(("speed", "time.estimated", "hardware.mon")):
                self._last_activity = time.monotonic()
                if not self._recovering:
                    self._last_valid_status[key] = match[2].strip()
            if key.startswith(("candidates", "time.estimated", "hardware.mon")) or key == "progress":
                self._maybe_emit(title, force=True)
            return
        if not line.strip() and self._block:
            self._maybe_emit(title, force=True)
            self._block = {}

    def _maybe_emit(self, title, force=False):
        if self._recovering:
            return
        now = time.monotonic()
        if not force and now - self._last_emit < 1.0:
            return
        self._last_emit = now
        block = self._block
        speed_values = [block.get("Speed.#*", ""), block.get("Speed.#1", "")]
        speed_values.extend(value for key, value in block.items() if key.lower().startswith("speed"))
        parsed_speed = next((parsed for value in speed_values if (parsed := parse_speed(value)) is not None), None)
        speed = format_speed(*parsed_speed) if parsed_speed else ""
        progress_text = block.get("Progress", "")
        current, total = 0, 0
        match = re.match(r"(\d+)\s*/\s*(\d+)", progress_text)
        if match:
            try:
                current, total = int(match.group(1)), int(match.group(2))
            except (TypeError, ValueError):
                current, total = 0, 0
        guess = next(
            (value for key, value in block.items() if key.lower().startswith("candidates")), "")
        eta = next(
            (value for key, value in block.items() if key.lower().startswith("time.estimated")), "")
        hardware = [(key.split('#')[-1], value) for key, value in block.items()
                    if key.lower().startswith("hardware.mon")]
        devices = dict(self._runtime_devices)
        for device in getattr(self.plan, "devices", ()):
            devices.setdefault(device.device_id, (device.name, device.memory_mb))
        ids = [device for device, _ in hardware] or list(self.plan.device_ids if self.plan else ()) or list(self._runtime_devices)
        identities = [devices.get(str(int(device))) for device in ids if str(device).isdigit()]
        names = " / ".join(device[0] for device in identities if device)
        capacity = " / ".join(f"{device[1] / 1024:g} GB" if device[1] >= 1024 else f"{device[1]:g} MB"
                              for device in identities if device and device[1] > 0)
        stats = {}
        for field, marker, unit in (("temperature", "Temp", "°C"), ("utilization", "Util", "%"),
                                   ("fan", "Fan", "%"), ("core_clock", "Core", "MHz"),
                                   ("memory_clock", "Mem", "MHz")):
            values = [re.search(rf"\b{marker}:\s*([\d.]+)", value) for _, value in hardware]
            if any(values):
                stats[field] = " / ".join(f"{float(value[1]):.1f}{unit}" if value else "—" for value in values)
        paused = self._pause_event.is_set()
        job = getattr(self, "_job_text", "")
        payload = {
            "title": f"{title}{'（已暂停）' if paused else ''}",
            "phase_id": getattr(self, "_job_phase", "") + ":compute",
            "counter_unit": "hashes", "speed_unit": "H/s",
            "current": current,
            "total": total,
            "speed": speed,
            "guess": guess,
            "job_text": job,
            "job_index": getattr(self, "_job_index", 0),
            "job_total": getattr(self, "_job_total", 0),
            "eta": normalize_eta(eta),
            "dictionary_stats": dict(self._dictionary_stats),
            "hw": names,
            "memory_capacity": capacity,
            **stats,
            "detail": f"{title}；{job}；速度 {speed or '—'}；进度 {progress_text or '—'}。",
            "indeterminate": total <= 0,
        }
        # 已发布计数与速度不是新样本，后续设备/ETA 片段不能重复参与采样。
        if not match:
            payload.pop("current")
            payload.pop("total")
            payload.pop("indeterminate")
        self._progress(payload)
        for key in tuple(block):
            if key == "Progress" or key.lower().startswith("speed"):
                block.pop(key)

    def _wait_exit(self):
        """输出排空后有界确认进程退出；停止键已在排空阶段发送一次。"""

        process = self._process
        if process is None:
            return -1
        try:
            return process.wait(timeout=self.EXIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            code = process.wait(timeout=self.KILL_TIMEOUT)
            if not self._stop_event.is_set():
                raise TimeoutError("hashcat 输出关闭后未正常退出，已终止进程。")
            return code

    def _cleanup_process(self):
        """异常和正常出口共同回收本次进程及输出线程，所有等待有上限。"""
        process = self._process
        self._pump_stop.set()
        if process is None:
            return
        if process.poll() is None:
            process.kill()
            process.wait(timeout=self.KILL_TIMEOUT)
        self._process_finished.set()
        if hasattr(process, "close_console"):
            process.close_console()
        if self._pump is not None:
            self._pump.join(timeout=2)
            if self._pump.is_alive():
                raise TimeoutError("hashcat 输出线程未退出，请检查残留进程。")
            self._pump = None
        self._close_pipes(process)
        if hasattr(process, "close_console"):
            process.close()
        self._process = None

    @staticmethod
    def _close_pipes(process):
        for stream in (getattr(process, "stdin", None), getattr(process, "stdout", None)):
            if stream is not None:
                stream.close()

    def _write_stdin(self, text):
        process = self._process
        if process is None or process.poll() is not None:
            return False
        try:
            stdin = process.stdin
            if stdin is not None:
                stdin.write(text.encode("ascii"))
                stdin.flush()
                return True
        except (OSError, ValueError):
            return False
        return False

    def _output_arguments(self):
        return ["--outfile", os.devnull]

    def _query_show(self, mode_flag):
        """用 --show 查询是否跑出；密码只返回内存，不记日志。"""

        try:
            completed = capture_process(
                [self.plan.exe, "--show", "-m", mode_flag, "--potfile-path",
                 str(self.plan.potfile), "--outfile-format", "3", "--quiet", self.plan.hash_file],
                self._stop_event,
                stderr=subprocess.DEVNULL,
                timeout=10,
                output_limit=64 * 1024,
                cwd=str(Path(self.plan.exe).parent),
            )
        except InterruptedError:
            raise
        except (OSError, TimeoutError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("hashcat 结果查询失败，请检查会话与程序。") from exc
        if completed.returncode != 0:
            raise RuntimeError(f"hashcat 结果查询异常退出（{completed.returncode}）。")
        text = completed.stdout.decode("utf-8", errors="replace").strip()
        if not text:
            return False, ""
        try:
            passwords = {bytes.fromhex(line.strip()) for line in text.splitlines()}
        except (ValueError, UnicodeDecodeError) as exc:
            raise RuntimeError("hashcat 结果格式无效，请检查程序版本与会话文件。") from exc
        if len(passwords) != 1 or not next(iter(passwords)):
            raise RuntimeError("hashcat 结果格式无效，请检查程序版本与会话文件。")
        from .ssid_candidate import result_password
        value = passwords.pop()
        password = result_password(value)
        self._password_encoded = password.encode("utf-8") != value
        return True, password


__all__ = ["HashcatPlan", "HashcatRunner"]
