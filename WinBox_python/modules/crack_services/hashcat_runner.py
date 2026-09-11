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

    def iter_jobs(self, cancel, progress):
        """共享 CPU/GPU 的惰性来源计划；取消在解压及成员边界生效，掩码最后执行。"""
        from .dictionary_sources import iter_dictionary_jobs
        cache = self.dictionary_cache if self.dictionary_cache is not None else self.session_dir / "dictionary-cache"
        for path, index, label in iter_dictionary_jobs(self.dictionaries, cache, cancel, progress):
            yield "dict", path, index, label
        if cancel.is_set():
            raise InterruptedError("字典准备已取消。")
        if self.mask:
            index = len(self.dictionaries) + 1
            yield "mask", self.mask, index, f"掩码 {index}/{index}（{self.mask}）"


class HashcatRunner:
    """由队列所属后台线程同步执行单个目标的字典+掩码计划。

    回调 progress_callback(dict) 携带 title/current/total/speed/detail；message_callback
    携带 (text, level)，绝不含密码；run 返回结果字典，password 只在内存中传递一次。暂停走 stdin
    的 p/r；Windows 停止经独立伪控制台发送 q，正常收尾提交引擎安全点，超时才强杀。
    """

    STARTUP_TIMEOUT = 120
    EXIT_TIMEOUT = 8
    KILL_TIMEOUT = 10
    SUPPORTS_PAUSE = not is_windows()

    def __init__(self, plan, progress_callback=None, message_callback=None):
        self.plan = plan
        self._progress = progress_callback or (lambda _payload: None)
        self._message = message_callback or (lambda _text, _level: None)
        self._stop_event = Event()
        self._pause_event = Event()
        self._process = None
        self._pump = None
        self._pump_stop = Event()
        self._diagnostic = FailureDiagnostic()
        self._forced_stop = False

    def request_pause(self, paused):
        """请求暂停/继续；不把发出交互键视为检查点已经保存。"""

        if not self.SUPPORTS_PAUSE:
            raise RuntimeError("Windows Hashcat 的控制台交互不能通过标准输入管道暂停。")
        if paused:
            self._pause_event.set()
        else:
            self._pause_event.clear()
        self._write_stdin("p" if paused else "r")

    def request_stop(self):
        """请求停止；先发 q 优雅退出，超时再强杀。"""

        self._stop_event.set()
        self._pause_event.clear()

    def run(self):
        """按字典顺序执行，跑出即停；取消保留现场以便同会话续跑。"""

        result = {}
        try:
            result = self._execute_plan()
        except InterruptedError:
            result = {"cracked": False, "cancelled": True, "error": ""}
        except Exception as exc:
            logging.getLogger(__name__).exception("Hashcat execution failed")
            result = {"cracked": False, "password": "", "exhausted": False, "error": str(exc)}
        finally:
            try:
                self._cleanup_process()
            except Exception as exc:
                previous = result.get("error", "")
                result = {"cracked": False, "error": f"{previous} 清理 hashcat 失败：{exc}".strip()}
        if result.get("error"):
            self._diagnostic.append(result["error"])
            try:
                path = self._diagnostic.save()
                result["error"] += f"\n失败诊断：{path}"
            except OSError as exc:
                result["error"] += f"\n失败诊断未能保存：{exc}"
        return result

    def _execute_plan(self):
        plan = self.plan
        if not plan.dictionaries and not plan.mask:
            return {"cracked": False, "password": "", "exhausted": False, "error": "没有可用的字典或掩码。"}
        total = len(plan.dictionaries) + bool(plan.mask)
        self._job_total = total
        for kind, payload, position, job_text in plan.iter_jobs(self._stop_event, self._progress):
            self._job_index = position
            self._job_total = len(plan.dictionaries) if kind == "dict" else total
            if self._stop_event.is_set():
                return {"cracked": False, "cancelled": True, "error": ""}
            outcome = self._run_single(kind, payload, job_text)
            if outcome.get("cracked") or outcome.get("error") or outcome.get("cancelled") or self._stop_event.is_set():
                return outcome
        if self._stop_event.is_set():
            return {"cracked": False, "cancelled": True, "exhausted": False, "error": ""}
        return {"cracked": False, "password": "", "exhausted": True, "error": ""}

    def _run_single(self, kind, payload, job_text=""):
        plan = self.plan
        mode_flag = "2500" if plan.mode == "2500" else "22000"
        # 已保存会话绑定输入版本及执行策略，字典改动后不能沿用旧偏移。
        inputs = [Path(plan.exe), Path(plan.hash_file)]
        if kind == "dict":
            inputs.append(Path(payload))
        stamps = tuple((str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns) for path in inputs)
        job_key = hashlib.sha256(repr(("backend-policy-2", kind, payload, stamps, plan.mode,
                                      plan.cpu_only, plan.device_ids, plan.cpu_threads, plan.workload)).encode("utf-8")).hexdigest()[:16]
        restore_file = plan.session_dir / f"{plan.session_name}-{job_key}.restore"
        completed_file = restore_file.with_suffix(".exhausted")
        if completed_file.is_file():
            if completed_file.stat().st_size != len(job_key) or completed_file.read_text(encoding="ascii") != job_key:
                raise ValueError(f"字典完成记录无效：{completed_file}，请检查会话文件。")
            return {"cracked": False, "exhausted": True, "error": ""}
        self._message(f"当前{job_text}", "info")
        self._job_phase = job_key
        args = [
            plan.exe, "--session", f"{plan.session_name}-{job_key}",
            "--restore-file-path", str(restore_file),
            "--potfile-path", str(plan.potfile),
            "--status", "--status-timer", "2", "--logfile-disable", "--outfile", os.devnull,
            "--workload-profile", str(max(1, min(int(plan.workload or 3), 4))),
            "-m", mode_flag,
            plan.hash_file,
        ]
        if plan.cpu_only:
            args.extend(["-D", "1", "--backend-ignore-cuda", "--backend-ignore-hip"])
        elif plan.device_ids:
            args.extend(["-D", "2", "-d", ",".join(plan.device_ids)])
        else:
            args.extend(["-D", "2"])
        if kind == "dict":
            args.extend(["-a", "0", payload])
            title = f"字典：{Path(payload).name}"
        else:
            args.extend(["-a", "3", payload])
            title = f"掩码：{payload}"
        if restore_file.exists():
            if not restore_file.is_file() or restore_file.stat().st_size == 0:
                raise ValueError(f"恢复文件无效：{restore_file}，请检查会话文件。")
            args = [plan.exe, "--session", f"{plan.session_name}-{job_key}",
                    "--restore-file-path", str(restore_file), "--restore"]
        if self._stop_event.is_set():
            return {"cracked": False, "cancelled": True, "error": ""}
        try:
            self._process = ConsoleProcess(args, cwd=str(Path(plan.exe).parent)) if is_windows() else subprocess.Popen(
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
        self._progress({"title": title, "detail": "hashcat 已启动，等待状态输出。",
                            "phase_id": job_key + ":startup",
                            "job_text": job_text, "job_index": self._job_index,
                            "job_total": self._job_total, "indeterminate": True})
        self._recent_lines = deque(maxlen=200)
        self._drain(title, job_text)
        code = self._wait_exit()
        self._cleanup_process()
        current_stamps = tuple((str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns) for path in inputs)
        if current_stamps != stamps:
            raise ValueError("输入或字典在运行期间发生变化；旧检查点不会用于新版本，请重新开始。")
        if self._stop_event.is_set():
            available = restore_file.is_file() and restore_file.stat().st_size > 0
            self._message("已保留引擎恢复文件，下次从安全检查点继续。" if available else
                          "当前字典没有可用恢复文件；下次需从该字典起点开始，此前已穷尽字典会跳过。", "info")
            return {"cracked": False, "cancelled": True, "error": ""}
        if code not in (0, 1):
            return {"cracked": False, "password": "", "exhausted": False,
                    "error": f"hashcat 异常退出（{code}）。{self._error_hint()}"}
        cracked, password = self._query_show(mode_flag)
        if cracked:
            return {"cracked": True, "password": password, "exhausted": False, "error": ""}
        if code == 0:
            raise RuntimeError("hashcat 报告已跑出，但结果查询为空。请检查 potfile 与会话文件后重试。")
        # 只有正常穷尽且结果查询成功才提交；不能把强杀退出码或 GUI 百分比当成完成。
        temporary = completed_file.with_suffix(".tmp")
        try:
            with temporary.open("w", encoding="ascii") as saved:
                saved.write(job_key)
                saved.flush()
                os.fsync(saved.fileno())
            temporary.replace(completed_file)
        finally:
            temporary.unlink(missing_ok=True)
        return {"cracked": False, "password": "", "exhausted": False, "error": ""}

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
        self._phase = "等待启动输出"
        self._preparation_mark = None
        self._status_seen = False
        from .output_protocol import HashcatOutputProtocol
        protocol = HashcatOutputProtocol(lambda line: self._parse_status_line(line, title),
                                         lambda phase, mark, percent: self._preparing(title, phase, mark, percent))
        stopping_at = None
        while True:
            if self._stop_event.is_set() and stopping_at is None:
                stopping_at = time.monotonic()
                self._write_stdin("q")
            if stopping_at is not None and not self._forced_stop and time.monotonic() - stopping_at >= self.EXIT_TIMEOUT:
                self._process.kill()
                self._process.wait(timeout=self.KILL_TIMEOUT)
                self._forced_stop = True
            if stopping_at is not None and time.monotonic() - stopping_at >= self.EXIT_TIMEOUT + self.KILL_TIMEOUT + 2:
                raise TimeoutError("停止后输出通道未关闭，请检查本次进程与终端清理。")
            if self._process.poll() is not None and hasattr(self._process, "close_console"):
                self._process.close_console()
            if stopping_at is None and time.monotonic() - self._last_activity >= self.STARTUP_TIMEOUT:
                raise TimeoutError(f"hashcat 在“{self._phase}”阶段连续 {self.STARTUP_TIMEOUT} 秒未报告新状态，已停止等待。"
                                   "无法仅凭无输出判断驱动故障；请检查字典存储、计算设备及最近诊断。")
            try:
                item = box.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                protocol.finish()
                if self._block:
                    self._maybe_emit(title, force=True)
                break
            if isinstance(item, Exception):
                raise OSError("读取 hashcat 输出失败") from item
            protocol.feed(item)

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
        if line.strip() and not line.lstrip().startswith(("WPA*", "Candidates", "Hash.Target")):
            self._recent_lines.append(line[:4096])
        match = _STATUS_LINE_RE.match(line.strip())
        if match:
            key = match.group(1).strip().lower()
            if not (key in {"status", "progress"} or key.startswith(("speed", "candidates", "time.estimated", "hardware.mon"))):
                return
            self._block[match.group(1).strip()] = match.group(2).strip()
            if key in {"status", "progress"}:
                self._status_seen = True
                self._phase = "运行"
                self._last_activity = time.monotonic()
            if key.startswith("candidates") or key == "progress":
                self._maybe_emit(title)
            return
        if not line.strip() and self._block:
            self._maybe_emit(title, force=True)
            self._block = {}

    def _maybe_emit(self, title, force=False):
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
        stats = {}
        for field, marker, unit in (("temperature", "Temp", "°C"), ("utilization", "Util", "%"),
                                   ("fan", "Fan", "%"), ("core_clock", "Core", "MHz"),
                                   ("memory_clock", "Mem", "MHz")):
            values = [re.search(rf"\b{marker}:\s*([\d.]+)", value) for _, value in hardware]
            if any(values):
                stats[field] = " / ".join(f"{float(value[1]):.1f}{unit}" if value else "—" for value in values)
        paused = self._pause_event.is_set()
        job = getattr(self, "_job_text", "")
        self._progress({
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
            "hw": " / ".join("#" + device for device, _ in hardware),
            **stats,
            "detail": f"{title}；{job}；速度 {speed or '—'}；进度 {progress_text or '—'}。",
            "indeterminate": total <= 0,
        })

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
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    def _write_stdin(self, text):
        process = self._process
        if process is None or process.poll() is not None:
            return
        try:
            stdin = process.stdin
            if stdin is not None:
                stdin.write(text.encode("ascii"))
                stdin.flush()
        except (OSError, ValueError):
            pass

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
            passwords = {bytes.fromhex(line.strip()).decode("utf-8") for line in text.splitlines()}
        except (ValueError, UnicodeDecodeError) as exc:
            raise RuntimeError("hashcat 结果格式无效，请检查程序版本与会话文件。") from exc
        if len(passwords) != 1 or not next(iter(passwords)):
            raise RuntimeError("hashcat 结果格式无效，请检查程序版本与会话文件。")
        return True, passwords.pop()


__all__ = ["HashcatPlan", "HashcatRunner"]
