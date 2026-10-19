"""aria2 子进程管理。

主要作用：负责 aria2c.exe 的启动、停止、RPC 就绪等待、输出排空和异常重启。

输入参数：初始化时传入 DownloadConfigManager；启动时从配置读取 aria2 路径、RPC、
下载目录、重试次数等参数。

返回值：公开方法主要通过 Qt signal 通知外层服务；`is_running` 返回当前进程状态。

副作用：会启动或结束 aria2c.exe 子进程，会通过 RPC 请求关闭 aria2，会发射 Qt 信号。

注意：本模块不直接操作 UI 控件；UI 更新由外层 `Aria2Downloader` 连接信号后处理。
"""

import os
import socket
import subprocess
import time
from pathlib import Path
from threading import Lock, Thread

from PySide6.QtCore import QObject, QTimer, Signal

from modules.config_manager import ARIA2_EXE, ARIA2_SESSION_FILE, DownloadConfigManager
from modules.download_services.aria2_rpc_client import Aria2RpcClient
from modules.download_services.engine_diagnostics import EngineDiagnostics
from modules.download_services.compatibility_mode import low_disk_io_mode_enabled
from modules.platform_services.process_service import kill_processes_by_name
from modules.platform_services.runtime import subprocess_creationflags


# aria2c.exe 启动后等待 RPC 就绪的超时时间（秒）
RPC_READY_TIMEOUT = 15

# aria2c.exe 启动后检查 RPC 是否就绪的间隔（秒）
RPC_READY_POLL = 0.3

# 子进程意外退出后的自动重启延迟（秒）
RESTART_DELAY = 3


def format_overall_download_limit(mbps):
    """把设置界面的 MB/s 小数转换为 aria2 可接受的整数 B/s。

    参数：mbps 是用户输入的总下载速度（MB/s），可为小数；0 或非法值表示不限速。
    返回值：aria2 参数值字符串。aria2 会拒绝 ``1.25M`` 这类小数字面量，因此必须传入
    ``1310720`` 这类整数 B/s，才能同时支持小数输入和精确全局限速。
    副作用：无。
    """

    try:
        normalized_mbps = max(0.0, float(mbps))
    except (TypeError, ValueError):
        normalized_mbps = 0.0
    if not normalized_mbps:
        return "0"
    return str(int(round(normalized_mbps * 1024 * 1024)))


class Aria2Process(QObject):
    """管理 aria2c.exe 子进程。

    负责根据配置拼接命令行参数、启动/停止子进程、等待 RPC 就绪，
    并在子进程异常退出时通过信号上报或延迟自动重启。
    """

    processStarted = Signal()
    processStopped = Signal()
    processCrashed = Signal(str)
    rpcReady = Signal()

    def __init__(self, download_manager=None, parent=None):
        """初始化进程管理器。

        参数：download_manager 用于读取下载和 aria2 配置；parent 是 Qt 父对象。
        副作用：创建自动重启 QTimer，不启动任何进程。
        """

        super().__init__(parent)
        self.download_manager = download_manager or DownloadConfigManager()
        self._process = None
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.timeout.connect(self._auto_restart)
        self._intentional_stop = False
        self._diagnostics = EngineDiagnostics()
        self._output_thread = None
        # 主窗口自动启动和用户首次下载都可能触发 start_async()。启动过程包含 RPC
        # 就绪等待，必须串行化，避免较慢电脑同时拉起多个 aria2c.exe 争用端口。
        self._start_lock = Lock()

    @property
    def is_running(self):
        """返回 aria2c.exe 子进程是否仍在运行。"""

        return self._process is not None and self._process.poll() is None

    @property
    def is_starting(self):
        """返回 aria2 是否正在启动和等待 RPC 就绪。

        返回值：True 表示已有 start() 调用正在执行；False 表示可发起新启动。
        副作用：无。下载页面据此将后续点击加入等待队列，避免重复启动子进程。
        """

        return self._start_lock.locked()

    def _drain_output(self, process, diagnostics):
        """后台线程持续读取合并输出，防止管道缓冲区填满导致进程阻塞。"""

        try:
            for line in iter(lambda: process.stdout.readline(8192), b""):
                diagnostics.feed(line)
        except (ValueError, OSError):
            pass
        finally:
            process.stdout.close()

    def failure_details(self, url, since):
        """按任务原始地址和开始时间返回脱敏诊断，不访问 RPC。"""
        return self._diagnostics.snapshot(url, since)

    @staticmethod
    def _is_port_in_use(host, port):
        """检查指定端口是否已被占用。"""

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            return s.connect_ex((host, port)) == 0

    def _kill_existing_aria2(self):
        """杀掉可能占用 RPC 端口的旧 aria2c.exe 进程。"""

        kill_processes_by_name("aria2c.exe")

    def start(self):
        """根据配置启动 aria2c.exe，并等待 RPC 就绪。

        返回值：无。
        副作用：可能启动 aria2c.exe 并同步等待 RPC；已有启动任务时直接返回，避免
        主窗口自动启动与用户点击下载并发占用同一 RPC 端口。
        """

        if not self._start_lock.acquire(blocking=False):
            return
        try:
            self._start_locked()
        finally:
            self._start_lock.release()

    def start_async(self):
        """在后台启动 aria2，并在创建线程前占用启动锁。

        返回值：True 表示本次请求已创建启动线程；False 表示已有启动任务或运行中的
        aria2，调用方应只将下载加入等待队列。
        副作用：创建守护线程执行 _start_locked()，不会阻塞 Qt 主线程。
        """

        if not self._start_lock.acquire(blocking=False):
            return False

        def run_start():
            try:
                self._start_locked()
            except Exception as exc:
                # 后台线程若因损坏配置、路径或系统异常直接退出，启动锁虽然会释放，
                # 但页面没有失败信号就会一直显示“正在启动下载引擎”。
                self.processCrashed.emit(f"aria2 启动异常：{exc}")
            finally:
                self._start_lock.release()

        Thread(target=run_start, daemon=True).start()
        return True

    def _start_locked(self):
        """在启动互斥锁内执行 aria2 创建和 RPC 就绪等待。

        返回值：无。
        副作用：启动 aria2c.exe、清理旧进程或通过信号报告错误。只能由 start() 调用，
        禁止绕过 start() 直接调用，否则会重新引入并发启动问题。
        """

        if self.is_running:
            return
        self._intentional_stop = False
        self._diagnostics = EngineDiagnostics()
        self._output_thread = None

        config = self.download_manager.load()
        aria2_path = self.download_manager.resolve_path(
            config.get("aria2", "aria2_path", fallback=str(ARIA2_EXE))
        )
        exe = Path(aria2_path)
        if not exe.exists() or not exe.is_file():
            self.processCrashed.emit(f"aria2c.exe 不存在：{exe}")
            return

        download_dir = self.download_manager.normalized_download_dir(
            config.get("download", "download_dir", fallback="")
        )
        max_concurrent = config.get("aria2", "max_concurrent_downloads", fallback="3")
        max_connection = config.get("aria2", "max_connection_per_server", fallback="8")
        split = config.get("aria2", "split", fallback="8")
        session_file = self.download_manager.resolve_path(
            config.get("aria2", "session_file", fallback=str(ARIA2_SESSION_FILE))
        )
        resume = self.download_manager.bool_value(
            config.get("download", "resume", fallback="true")
        )
        rpc_enabled = self.download_manager.bool_value(
            config.get("aria2_rpc", "enabled", fallback="true")
        )
        rpc_host = config.get("aria2_rpc", "host", fallback="127.0.0.1")
        rpc_port = config.get("aria2_rpc", "port", fallback="6800")
        rpc_secret = config.get("aria2_rpc", "secret", fallback="")
        retry_times = config.get("download", "retry_times", fallback="3")
        retry_interval = config.get("download", "retry_interval", fallback="5")
        # aria2 的动态全局限速在低速、高并发时会出现缓冲突发甚至停滞。运行中的
        # 总限速由 Aria2Downloader 按任务均分为 max-download-limit；全局值始终保持
        # 不限速，避免两个限速器互相影响。
        overall_limit = "0"
        low_disk_io_mode = low_disk_io_mode_enabled(config)
        if low_disk_io_mode:
            # 兼容模式不仅取消预分配，还必须消除同一文件多片段并发写入。否则虚拟磁盘仍会
            # 因高频随机写入卡顿，单独 --file-allocation=none 没有实际保护作用。
            max_concurrent = "1"
            max_connection = "1"
            split = "1"
        # 兼容模式不预写完整目标文件，收到多少数据才写入多少数据。默认显式使用 prealloc，
        # 保持现有稳定机器的大文件连续分配行为。
        file_allocation = "none" if low_disk_io_mode else "prealloc"

        # 如果端口被旧 aria2 占用，先清理旧进程，避免复用带隐藏代理的旧 RPC。
        if rpc_enabled and self._is_port_in_use(rpc_host, int(rpc_port)):
            self._kill_existing_aria2()
            # taskkill 是异步的。必须等待端口实际释放，否则 aria2 可能启动失败，或
            # RPC 客户端会误连到其他 HTTP 服务并得到难以理解的 HTTP 400。
            release_deadline = time.monotonic() + 3
            while self._is_port_in_use(rpc_host, int(rpc_port)) and time.monotonic() < release_deadline:
                time.sleep(0.1)
            if self._is_port_in_use(rpc_host, int(rpc_port)):
                self.processCrashed.emit(
                    f"aria2 RPC 端口 {rpc_host}:{rpc_port} 已被其他程序占用。"
                    "请关闭占用该端口的软件，或在下载设置中修改 RPC 端口后重试。"
                )
                return

        args = [
            str(exe),
            "--enable-rpc",
            "--no-conf=true",
            "--rpc-listen-all=false",
            f"--rpc-listen-port={rpc_port}",
            f"--dir={download_dir}",
            f"--max-concurrent-downloads={max_concurrent}",
            f"--max-connection-per-server={max_connection}",
            f"--split={split}",
            f"--max-overall-download-limit={overall_limit}",
            f"--file-allocation={file_allocation}",
            f"--max-tries={retry_times}",
            f"--retry-wait={retry_interval}",
            "--console-log-level=warn",
            "--enable-color=false",
            "--show-console-readout=false",
            "--summary-interval=0",
            "--human-readable=true",
            f"--save-session={session_file}",
            "--save-session-interval=30",
            "--allow-overwrite=false",
            "--auto-file-renaming=false",
            "--check-certificate=false",
            f"--continue={'true' if resume else 'false'}",
        ]

        if rpc_enabled and rpc_secret:
            args.append(f"--rpc-secret={rpc_secret}")

        if rpc_enabled and rpc_host and rpc_host != "127.0.0.1":
            args.append("--rpc-listen-all=true")

        # 启动 aria2 时清理代理环境变量，避免父进程代理影响直连下载。
        env = os.environ.copy()
        for key in (
            "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
            "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy",
        ):
            env.pop(key, None)
        try:
            self._process = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=subprocess_creationflags(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self.processCrashed.emit(f"启动 aria2c.exe 失败：{exc}")
            self._process = None
            return

        self.processStarted.emit()

        self._output_thread = Thread(target=self._drain_output,
                                     args=(self._process, self._diagnostics), daemon=True)
        self._output_thread.start()

        if rpc_enabled:
            rpc = Aria2RpcClient(host=rpc_host, port=int(rpc_port), secret=rpc_secret)
            deadline = time.monotonic() + RPC_READY_TIMEOUT
            while time.monotonic() < deadline:
                if not self.is_running:
                    break
                try:
                    rpc.get_version()
                    self.rpcReady.emit()
                    return
                except (ConnectionError, RuntimeError):
                    time.sleep(RPC_READY_POLL)

            if self.is_running:
                stderr_tail = self._diagnostics.snapshot()
                msg = "aria2 RPC 启动超时，请检查端口是否被占用。"
                if stderr_tail:
                    msg += f"\n\naria2 错误输出：\n{stderr_tail}"
                self.processCrashed.emit(msg)
                self.stop()
            else:
                self._on_process_finished()
        else:
            self.rpcReady.emit()

    def stop(self):
        """停止 aria2 进程。优先通过 RPC 关闭，再强制终止。"""

        self._intentional_stop = True
        self._restart_timer.stop()

        if self._process is None:
            return

        config = self.download_manager.load()
        rpc_host = config.get("aria2_rpc", "host", fallback="127.0.0.1")
        rpc_port = config.get("aria2_rpc", "port", fallback="6800")
        rpc_secret = config.get("aria2_rpc", "secret", fallback="")

        try:
            rpc = Aria2RpcClient(host=rpc_host, port=int(rpc_port), secret=rpc_secret)
            rpc.shutdown()
            self._process.wait(timeout=5)
        except Exception:
            try:
                self._process.kill()
                self._process.wait(timeout=3)
            except Exception:
                pass

        self._process = None
        if self._output_thread is not None:
            self._output_thread.join(timeout=2)
            self._output_thread = None
        self.processStopped.emit()

    def _on_process_finished(self):
        """子进程退出后的处理（自动重启/报错）。"""

        if self._process is None:
            return

        stderr_output = self._diagnostics.snapshot()
        self._process = None

        if not self._intentional_stop:
            self.processCrashed.emit(stderr_output or "aria2c.exe 意外退出。")
            self._restart_timer.start(int(RESTART_DELAY * 1000))

    def _auto_restart(self):
        """延迟自动重启 aria2 进程。"""

        if not self._intentional_stop:
            self.start()
