"""hashcat 会话执行器：后台线程跑包，支持暂停、继续与取消。"""

import re
import hashlib
import logging
import subprocess
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from uuid import uuid4
from typing import Tuple

from modules.platform_services.runtime import is_windows, subprocess_creationflags
from .device_probe import runtime_error_hint


_STATUS_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z.#0-9 ]*?)\.*:\s*(.*)$")


@dataclass
class HashcatPlan:
    """一次目标的跑包计划：字典按序逐个跑，可选掩码收尾。

    dictionaries 是启用的字典绝对路径；mask 为空跳过掩码；device_ids 为空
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


class HashcatRunner:
    """由队列所属后台线程同步执行单个目标的字典+掩码计划。

    回调 progress_callback(dict) 携带 title/current/total/speed/detail；message_callback
    携带 (text, level)，绝不含密码；run 返回结果字典，password 只在内存中传递一次。暂停走 stdin
    的 p/r，停止走 q + 超时强杀；任何异常都转 error 正常结束，不抛到主线程。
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
        self._raw_log = None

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
        except Exception as exc:
            logging.getLogger(__name__).exception("Hashcat execution failed")
            result = {"cracked": False, "password": "", "exhausted": False, "error": str(exc)}
        finally:
            try:
                self._cleanup_process()
            except Exception as exc:
                previous = result.get("error", "")
                result = {"cracked": False, "error": f"{previous} 清理 hashcat 失败：{exc}".strip()}
            if self._raw_log is not None:
                try:
                    self._raw_log.close()
                except OSError as exc:
                    previous = result.get("error", "")
                    result = {"cracked": False, "error": f"{previous} 保存原始日志失败：{exc}".strip()}
                finally:
                    self._raw_log = None
        return result

    def _execute_plan(self):
        plan = self.plan
        jobs = [("dict", path) for path in plan.dictionaries]
        if plan.mask:
            jobs.append(("mask", plan.mask))
        if not jobs:
            return {"cracked": False, "password": "", "exhausted": False, "error": "没有可用的字典或掩码。"}
        total = len(jobs)
        self._job_total = total
        for position, (kind, payload) in enumerate(jobs, 1):
            self._job_index = position
            if self._stop_event.is_set():
                return {"cracked": False, "cancelled": True, "error": ""}
            if kind == "dict":
                job_text = f"字典 {position}/{total}（{Path(payload).name}）"
            else:
                job_text = f"掩码 {position}/{total}（{payload}）"
            outcome = self._run_single(kind, payload, job_text)
            if outcome.get("cracked") or outcome.get("error") or self._stop_event.is_set():
                return outcome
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
        log_path = plan.session_dir / f"{plan.session_name}-{job_key}-{uuid4().hex[:8]}.log"
        if self._raw_log is not None:
            self._raw_log.close()
        self._raw_log = log_path.open("wb")
        self._message(f"本次完整原始输出保存到：{log_path}", "info")
        args = [
            plan.exe, "--session", f"{plan.session_name}-{job_key}",
            "--restore-file-path", str(restore_file),
            "--potfile-path", str(plan.potfile),
            "--status", "--status-timer", "2",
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
            self._process = subprocess.Popen(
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
                            "job_text": job_text, "job_index": self._job_index,
                            "job_total": self._job_total, "indeterminate": True})
        self._recent_lines = deque(maxlen=200)
        self._drain(title, job_text)
        code = self._wait_exit()
        self._cleanup_process()
        if self._stop_event.is_set():
            return {"cracked": False, "cancelled": True, "error": ""}
        if code not in (0, 1):
            return {"cracked": False, "password": "", "exhausted": False,
                    "error": f"hashcat 异常退出（{code}）。{self._error_hint()}"}
        cracked, password = self._query_show(mode_flag)
        if cracked:
            return {"cracked": True, "password": password, "exhausted": False, "error": ""}
        if code == 0:
            raise RuntimeError("hashcat 报告已跑出，但结果查询为空。请检查 potfile 与会话文件后重试。")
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
        return "请核对完整原始日志中的最终退出原因。\n" + text.strip()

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
        box: queue.Queue = queue.Queue()

        def pump():
            try:
                for raw in iter(stream.readline, b""):
                    if self._raw_log is not None:
                        self._raw_log.write(raw)
                    box.put(raw)
            except (OSError, ValueError) as exc:
                box.put(exc)
            finally:
                try:
                    if self._raw_log is not None:
                        self._raw_log.flush()
                except (OSError, ValueError) as exc:
                    box.put(exc)
                finally:
                    box.put(None)

        worker = Thread(target=pump, daemon=True, name="WinBoxHashcatPump")
        self._pump = worker
        worker.start()
        self._block = {}
        self._job_text = job_text
        self._last_emit = 0.0
        startup_deadline = time.monotonic() + self.STARTUP_TIMEOUT
        self._status_seen = False
        while True:
            if self._stop_event.is_set():
                break
            if not self._status_seen and time.monotonic() >= startup_deadline:
                raise TimeoutError("hashcat 启动后未在时限内报告状态，请检查计算设备驱动。")
            try:
                item = box.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                break
            if isinstance(item, Exception):
                raise OSError("读取 hashcat 输出失败") from item
            text = item.decode("utf-8", errors="replace")
            if text.strip():
                self._recent_lines.append(text)
            self._parse_status_line(text, title)

    def _parse_status_line(self, line, title):
        match = _STATUS_LINE_RE.match(line.strip())
        if match:
            self._block[match.group(1).strip()] = match.group(2).strip()
            key = match.group(1).strip().lower()
            if key in {"status", "progress"}:
                self._status_seen = True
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
        speed = block.get("Speed.#1", next(
            (value for key, value in block.items() if key.lower().startswith("speed")), ""))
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
        hw_parts = [
            f"{key.split('#')[-1]} {value}"
            for key, value in block.items() if key.lower().startswith("hardware.mon")
        ]
        paused = self._pause_event.is_set()
        job = getattr(self, "_job_text", "")
        self._progress({
            "title": f"{title}{'（已暂停）' if paused else ''}",
            "current": current,
            "total": total,
            "speed": speed,
            "guess": guess,
            "job_text": job,
            "job_index": getattr(self, "_job_index", 0),
            "job_total": getattr(self, "_job_total", 0),
            "eta": eta,
            "hw": " ｜ ".join(hw_parts[:4]),
            "detail": f"{title}；{job}；速度 {speed or '—'}；进度 {progress_text or '—'}。",
            "indeterminate": total <= 0,
        })

    def _wait_exit(self):
        """等进程自然退出；停止请求下先给 q 生效时间，超时强杀。"""

        process = self._process
        if process is None:
            return -1
        if self._stop_event.is_set():
            self._write_stdin("q")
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
        if process is None:
            return
        if process.poll() is None:
            process.kill()
            process.wait(timeout=self.KILL_TIMEOUT)
        if self._pump is not None:
            self._pump.join(timeout=2)
            if self._pump.is_alive():
                raise TimeoutError("hashcat 输出线程未退出，请检查残留进程。")
            self._pump = None
        self._close_pipes(process)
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
                stdin.write((text + "\n").encode("ascii"))
                stdin.flush()
        except (OSError, ValueError):
            pass

    def _query_show(self, mode_flag):
        """用 --show 查询是否跑出；密码只返回内存，不记日志。"""

        try:
            completed = subprocess.run(
                [self.plan.exe, "--show", "-m", mode_flag, "--potfile-path",
                 str(self.plan.potfile), "--outfile-format", "3", "--quiet", self.plan.hash_file],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=subprocess_creationflags(),
                cwd=str(Path(self.plan.exe).parent),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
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
