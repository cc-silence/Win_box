# ///////////////////////////////////////////////////////////////
#
# BY: WANDERSON M.PIMENTA
# PROJECT MADE WITH: Qt Designer and PySide6
# V: 1.0.0
#
# This project can be used freely for all uses, as long as they maintain the
# respective credits only in the Python scripts, any information in the visual
# interface (GUI) can be modified without any implication.
#
# There are limitations on Qt licenses if you want to use your products
# commercially, I recommend reading them on the official website:
# https://doc.qt.io/qtforpython/licenses.html
#
# ///////////////////////////////////////////////////////////////

"""
aria2 下载引擎模块
=====================

职责范围：
  1. 管理 aria2c.exe 子进程的生命周期（启动、监听、关闭、重启）
  2. 通过 JSON-RPC 与 aria2 通信（添加、暂停、恢复、移除、状态查询）
  3. 维护下载队列，按软件分类创建子目录
  4. 通过 Qt 信号向 UI 上报进度、状态变更、错误信息

使用方式：
  downloader = Aria2Downloader(config_manager)
  downloader.start()
  gid = downloader.download("https://...", "软件名")
  downloader.pause(gid)
  downloader.resume(gid)
  downloader.stop()

依赖：
  - 下载任务、RPC 客户端、aria2 进程管理已拆分到 download_services
  - 配置文件通过 DownloadConfigManager 注入
"""

import time
import logging
from collections import OrderedDict

from PySide6.QtCore import QObject, QTimer, Signal

from modules.config_manager import DownloadConfigManager
from .aria2_process import Aria2Process
from .aria2_rpc_client import Aria2RpcClient
from .download_task import DownloadTask
from .range_fallback import STREAM_FLAG, single_stream_options
from .aria2_poll_coordinator import Aria2PollCoordinator
from .aria2_task_commands import Aria2TaskCommandService


# ======================================================================
# 常量
# ======================================================================

# aria2 进度轮询间隔（毫秒），兼顾 UI 响应速度和 RPC 请求频率
POLL_INTERVAL_MS = 800

# 只有 aria2 已经拿到文件总大小、确认进入实际下载阶段后，才检查长期无字节进展。
# 连接建立、DNS/TLS、重定向和分块响应阶段可能暂时没有 totalLength，不能被误判为失败。
NO_PROGRESS_TIMEOUT_SECONDS = 120

# 最后一个下载结束后保留 aria2 的时间（毫秒）。短暂保留可避免连续下载时反复创建
# 子进程；超时后释放 aria2c.exe 的内存和本地 RPC 端口。
IDLE_SHUTDOWN_DELAY_MS = 15_000

# ======================================================================
# 下载引擎主服务
# ======================================================================

class Aria2Downloader(QObject):
    """下载引擎主服务，组合子进程管理 + RPC 通信 + 任务队列。

    职责：
      - 外部调用入口（添加/暂停/恢复/移除下载）
      - 定时轮询所有活跃任务的状态
      - 维护下载任务列表，通过信号向 UI 报告变更
      - 自动管理并发数（aria2 内部处理并发，本服务只跟踪状态）

    信号：
      taskAdded(task: DownloadTask)              - 新任务创建
      taskStatusChanged(task: DownloadTask)       - 任务状态变化（含进度更新）
      taskCompleted(task: DownloadTask)           - 任务完成
      taskFailed(task: DownloadTask)              - 任务失败（耗尽重试次数）
       taskRemoved(task: DownloadTask)             - 任务被移除
       allTasksCompleted()                         - 所有任务完成
       engineError(message: str)                   - 引擎错误（进程崩溃/RPC 中断）
       engineReady()                               - 引擎已就绪
       activityChanged()                           - 任务或引擎忙闲状态变化
    """

    networkProgress = Signal(str, str, str)  # software_id, message, level
    taskAdded = Signal(object)
    taskStatusChanged = Signal(object)
    taskCompleted = Signal(object)
    taskFailed = Signal(object)
    taskRemoved = Signal(object)
    allTasksCompleted = Signal()
    engineError = Signal(str)
    engineReady = Signal()
    engineStartFailed = Signal(str)
    activityChanged = Signal()
    def __init__(self, download_manager=None, parent=None):
        super().__init__(parent)
        self.download_manager = download_manager or DownloadConfigManager()
        self._process_manager = Aria2Process(self.download_manager, self)
        self._rpc = None
        self._stream_resources = OrderedDict()
        self._tasks = {}             # gid -> DownloadTask
        self._tasks_by_software = {} # software_id -> DownloadTask
        # 任务 RPC 命令和动态限速独立于进程/轮询生命周期，统一由服务层处理。
        self._task_commands = Aria2TaskCommandService(
            self.download_manager,
            self.engineError.emit,
            self.networkProgress.emit,
        )
        # 轮询协调器独占 QThread 和 worker；下载器只接收结果并更新任务模型。
        self._poll_coordinator = Aria2PollCoordinator(POLL_INTERVAL_MS, self)
        self._poll_coordinator.status_ready.connect(self._update_tasks_from_list)
        self._poll_coordinator.task_error.connect(self._on_poll_worker_task_error)
        self._poll_coordinator.connection_error.connect(self._on_poll_worker_connection_error)
        self._idle_shutdown_timer = QTimer(self)
        self._idle_shutdown_timer.setSingleShot(True)
        self._idle_shutdown_timer.timeout.connect(self._stop_if_idle)

        # 连接进程管理器的信号
        self._process_manager.rpcReady.connect(self._on_rpc_ready)
        self._process_manager.processCrashed.connect(self._on_process_crashed)
        self._process_manager.processStopped.connect(self._on_process_stopped)
        self._activity_change_pending = False
        # 大文件预分配、宿主磁盘卡顿时 aria2 可能短暂无法响应 RPC。轮询不能每 0.8 秒
        # 重复刷屏；只记录最近一次提示时间，任务仍保留给后续轮询和断点续传。
        self._last_transient_rpc_error_at = 0.0
        # 统一任务、引擎事件为一次延迟通知，确保接收方读取到的是本轮操作完成后的状态。
        for signal in (
            self.taskAdded, self.taskCompleted, self.taskFailed,
            self.taskRemoved, self.allTasksCompleted, self.engineError, self.engineReady,
        ):
            signal.connect(self._queue_activity_changed)

    # ---- 公开接口 ----

    @property
    def is_ready(self):
        """引擎是否已就绪（RPC 可用）。"""
        return self._rpc is not None

    @property
    def is_process_running(self):
        """aria2c.exe 子进程是否在运行。"""
        return self._process_manager.is_running

    @property
    def is_starting(self):
        """aria2 是否正在创建进程并等待 RPC 就绪。

        返回值：True 表示已有后台启动操作；False 表示尚未启动或启动已结束。
        副作用：无。页面层可用它避免为每次下载点击重复调用 start_async()。
        """

        return self._process_manager.is_starting

    @property
    def active_tasks(self):
        """返回当前活跃和等待中的任务列表。"""
        return [t for t in self._tasks.values() if t.status in ("active", "waiting", "paused")]

    @property
    def main_window_blocking_tasks(self):
        """返回仍会修改下载页面的下载中或等待任务。

        返回值：状态为 active 或 waiting 的任务列表。
        副作用：无。
        调用限制：暂停任务不在此列表中。暂停状态已写入 download_state.json，aria2 仍通过
        active_tasks 保持进程以便断点续传，但主窗口页面可以安全释放。
        """
        return [t for t in self._tasks.values() if t.status in ("active", "waiting")]

    @property
    def completed_tasks(self):
        """返回已结束的任务列表。"""
        return [t for t in self._tasks.values() if t.is_terminal()]

    def start(self):
        """启动 aria2 进程并初始化 RPC 连接。"""
        self._process_manager.start()
        self._queue_activity_changed()

    def start_async(self):
        """后台启动 aria2 进程，避免 RPC 就绪等待阻塞主界面。

        主要作用：把原本同步的 start() 放到普通后台线程中执行。
        输入参数：无。
        返回值：无。
        副作用：会启动 aria2c.exe 子进程，并通过已有 Qt signal 通知 UI。
        注意：start() 内部只操作进程和发射信号，不直接修改界面控件；界面更新仍由
        信号槽回到 Qt 主线程处理。
        """

        started = self._process_manager.start_async()
        self._queue_activity_changed()
        return started

    def stop(self):
        """停止引擎：关闭 RPC 连接、停止轮询、关闭 aria2 进程。"""
        self._cancel_idle_shutdown()
        self._stop_poll_worker()
        self._rpc = None
        self._process_manager.stop()
        self._task_commands.close_proxy_bridges()

    def download(self, url, software_id, software_name, filename=None,
                 save_dir=None, options=None, max_retries=3):
        """添加一个下载任务。

        参数：
            url: 下载链接
            software_id: 软件 ID（用于跟踪去重）
            software_name: 软件显示名称
            filename: 可选，指定保存的文件名
            save_dir: 可选，指定保存目录（绝对路径）
            options: 可选，传递给 aria2 的额外选项字典
            max_retries: 最大重试次数
        返回：DownloadTask 对象（gid 可能为 None）
        """
        # 有新任务进入时取消空闲关闭倒计时，保持同一 aria2 进程继续服务。
        self._cancel_idle_shutdown()
        if not self._rpc:
            self.engineError.emit("下载引擎未就绪，请先启动 aria2。")
            return None

        # 每次提交任务前读取最新配置。总限速会在新任务加入后重新均分给全部活跃任务。
        self._load_configured_total_download_limit()

        # 如果该软件已经在下载或等待，不去重添加
        existing = self._tasks_by_software.get(software_id)
        if existing and existing.status in ("active", "waiting"):
            if existing.url and existing.url != url:
                # 下载源切换后旧任务仍可能停留在 aria2 中。继续返回旧任务会让调用方
                # 看似重新开始，实际上仍卡在旧 URL；先强制移除，再提交当前检测结果。
                self.cancel(existing.gid)
                existing = None
            else:
                return existing

        options = dict(options or {})
        if (software_id, url) in self._stream_resources:
            options.update(single_stream_options())

        task = DownloadTask(
            url=url,
            software_id=software_id,
            software_name=software_name,
            filename=filename,
            save_dir=save_dir,
            max_retries=max_retries,
            options=options,
        )

        try:
            gid = self._task_commands.submit(self._rpc, task)
            task.gid = gid
            task.status = "active"
        except (ConnectionError, RuntimeError) as exc:
            task.status = "error"
            if isinstance(exc, ConnectionError):
                if self._should_fail_for_rpc_error(exc):
                    self._fail_tasks_after_rpc_disconnect(exc)
                    task.error_message = self._rpc_disconnect_message(exc)
                else:
                    self._report_transient_rpc_error("添加下载", exc)
                    task.error_message = (
                        f"下载引擎暂时无响应：{exc}。"
                        "当前任务未能确认提交，请稍后重新点击下载。"
                    )
            else:
                task.error_message = f"添加下载任务失败：{exc}"
            self._emit_task_failed_later(task)
            if not isinstance(exc, ConnectionError):
                self.engineError.emit(task.error_message)
            return task

        self._tasks[gid] = task
        self._tasks_by_software[software_id] = task
        self._sync_poll_worker_gids()
        if not self._rebalance_task_download_limits():
            # 限速无法确认时不让新任务以不限速状态继续运行。
            self._tasks.pop(gid, None)
            self._tasks_by_software.pop(software_id, None)
            self._sync_poll_worker_gids()
            try:
                self._task_commands.remove(self._rpc, task)
            except (ConnectionError, RuntimeError):
                pass
            task.status = "error"
            # 调用方以 gid 是否存在判断任务是否已被 aria2 接管。这里已经撤销任务，必须
            # 清空 gid；否则多文件调用方会把失败任务又当成下载中任务写回页面状态。
            task.gid = None
            task.error_message = "总下载限速应用失败，已取消提交下载任务。"
            self._emit_task_failed_later(task)
            return task
        self.taskAdded.emit(task)

        self._sync_poll_worker_gids()

        return task

    def pause(self, gid_or_software_id):
        """暂停下载任务，并处理 aria2 状态切换期间的短暂拒绝。

        参数：gid_or_software_id 是 aria2 GID 或 WinBox 软件 ID。
        返回值：True 表示任务已暂停；False 表示任务已结束、引擎不可用或重试后仍不能暂停。
        副作用：会调用 aria2 pause/tellStatus；任务刚完成或失败时会同步状态并触发现有
        完成、失败重试流程，避免 UI 把正常状态切换误报为“下载引擎不可用”。
        """
        task = self._find_task(gid_or_software_id)
        if task is None or task.status not in ("active", "waiting"):
            return False
        if not self._rpc:
            self.engineError.emit("下载引擎已停止，无法暂停任务。请重新启动下载后再试。")
            return False
        try:
            self._pause_task(task)
            return True
        except (ConnectionError, RuntimeError) as exc:
            if isinstance(exc, ConnectionError):
                if self._should_fail_for_rpc_error(exc):
                    self._fail_tasks_after_rpc_disconnect(exc)
                else:
                    self._report_transient_rpc_error("暂停下载", exc, force=True)
                return False

            if self._is_pause_state_race(exc) and self._reconcile_pause_state(task):
                # tellStatus 表明任务仍在运行时再尝试一次。aria2 完成任务的瞬间会
                # 拒绝 forcePause；第二次请求使用刚同步的真实状态，避免误报引擎故障。
                if task.status in ("active", "waiting"):
                    try:
                        self._pause_task(task)
                        return True
                    except (ConnectionError, RuntimeError) as retry_exc:
                        self.engineError.emit(f"暂停重试失败：{retry_exc}")
                        return False
                # 任务已 complete/error/removed 时 _update_tasks_from_list 已经向页面
                # 发射对应状态，暂停按钮无需再显示“引擎不可用”。
                return False

            self.engineError.emit(f"暂停失败：{exc}")
            return False

    def _pause_task(self, task):
        """执行一次成功暂停后的本地状态更新。

        参数：task 是已经确认处于 active/waiting 的 DownloadTask。
        返回值：无。副作用：向 aria2 发 pause RPC，并更新任务、限速和队列信号。
        """

        self._task_commands.pause(self._rpc, task)
        task.status = "paused"
        self._rebalance_task_download_limits()
        # 暂停任务仍需要保留在 aria2 中，不能被当作空闲状态关闭。
        self._cancel_idle_shutdown()
        self.taskStatusChanged.emit(task)
        self._queue_activity_changed()

    @staticmethod
    def _is_pause_state_race(error):
        """判断 aria2 是否因任务状态刚切换而拒绝暂停。"""

        return "cannot be paused now" in str(error).casefold()

    def _reconcile_pause_state(self, task):
        """暂停被拒绝后读取 aria2 的真实状态并同步本地任务。

        返回值：True 表示已成功读取并处理状态；False 表示无法确认，调用方应保留原错误。
        副作用：可能触发任务完成、失败重试或移除信号，不直接操作 UI 控件。
        """

        try:
            status = self._rpc.tell_status(
                task.gid,
                keys=[
                    "gid", "status", "totalLength", "completedLength", "downloadSpeed",
                    "errorCode", "errorMessage",
                ],
            )
        except (ConnectionError, RuntimeError):
            return False
        self._update_tasks_from_list([status])
        return True

    def resume(self, gid_or_software_id):
        """恢复被暂停的下载任务。"""
        task = self._find_task(gid_or_software_id)
        if task is None or task.status != "paused":
            return False
        if not self._rpc:
            self.engineError.emit("下载引擎已停止，无法恢复任务。请重新启动下载后再试。")
            return False
        try:
            if task.options.get(STREAM_FLAG):
                self._retry_task(task, restart_paused=True)
                self.taskStatusChanged.emit(task)
                self._queue_activity_changed()
                return task.status == "active"
            self._task_commands.resume(self._rpc, task)
            self._task_commands.report_network(task)
            task.status = "active"
            self._rebalance_task_download_limits()
            self._cancel_idle_shutdown()
            self.taskStatusChanged.emit(task)
            self._queue_activity_changed()
            return True
        except (ConnectionError, RuntimeError) as exc:
            if isinstance(exc, ConnectionError):
                if self._should_fail_for_rpc_error(exc):
                    self._fail_tasks_after_rpc_disconnect(exc)
                else:
                    self._report_transient_rpc_error("恢复下载", exc, force=True)
            else:
                self.engineError.emit(f"恢复下载失败：{exc}")
            return False

    def cancel(self, gid_or_software_id):
        """取消下载任务并从列表中移除。"""
        task = self._find_task(gid_or_software_id)
        if task is None:
            return False
        gid = task.gid
        try:
            if self._rpc and task.status in ("active", "paused", "waiting"):
                self._task_commands.remove(self._rpc, task)
        except (ConnectionError, RuntimeError):
            pass
        finally:
            task.status = "removed"
            self._remove_task(gid)
            self.taskRemoved.emit(task)
            self._schedule_idle_shutdown_if_possible()
        return True

    def cancel_all(self):
        """取消所有活跃和等待中的任务。"""
        gids = list(self._tasks.keys())
        for gid in gids:
            task = self._tasks.get(gid)
            if task and task.status in ("active", "paused", "waiting"):
                self.cancel(gid)

    def pause_all(self):
        """暂停所有活跃任务。"""
        for task in list(self._tasks.values()):
            if task.status == "active":
                self.pause(task.gid)

    def resume_all(self):
        """恢复所有已暂停的任务。"""
        for task in list(self._tasks.values()):
            if task.status == "paused":
                self.resume(task.gid)

    def get_task(self, gid_or_software_id):
        """根据 GID 或软件 ID 查找任务。"""
        return self._find_task(gid_or_software_id)

    def get_all_tasks(self):
        """获取所有任务列表。"""
        return list(self._tasks.values())

    def set_total_download_limit_mbps(self, limit_mbps):
        """立即修改 WinBox 下载任务合计的总下载限速。

        参数：limit_mbps 是所有任务合计的 MB/s 上限，可带小数；0 表示不限速。
        返回值：True 表示已应用到当前活跃任务；False 表示任务选项修改或核验失败。
        副作用：更新内存中的总上限，并通过 aria2.changeOption() 重新分配各任务速度；
        不使用会导致低速下载停滞的 changeGlobalOption()。
        """

        self._task_commands.set_total_download_limit_mbps(limit_mbps)
        return self._rebalance_task_download_limits()

    def _load_configured_total_download_limit(self):
        """读取 download.ini 中的总下载限速到内存。

        返回值：无。
        副作用：更新 self._total_download_limit_bps；不发 RPC，调用方在任务集合变更后通过
        _rebalance_task_download_limits() 一次性写入 aria2，避免重复调速。
        """

        self._task_commands.load_configured_total_download_limit()

    def _rebalance_task_download_limits(self):
        """按活跃任务数均分总上限，并核验每个任务的 aria2 选项。

        返回值：True 表示所有活跃/等待任务已获得预期上限；False 表示 RPC 修改失败。
        副作用：调用 aria2.changeOption() 修改每项的 max-download-limit。总值除以任务数
        后向下取整，所有任务上限之和不会超过用户设置的总下载限速。
        """

        return self._task_commands.rebalance(
            self._rpc,
            self._tasks.values(),
            self._is_task_no_longer_limit_mutable,
        )

    def _is_task_no_longer_limit_mutable(self, task):
        """判断限速 RPC 被拒绝的任务是否已在 aria2 侧结束。

        参数 task 是 changeOption() 返回错误的 DownloadTask。返回值为 True 表示任务已不再
        是 active/waiting，调用方应跳过它；False 表示任务仍在运行，原错误需要继续上报。
        副作用：向 aria2 查询一次状态，不修改任务或页面。GID 查询本身失败时按已失效处理，
        因为该任务无法再接受解除限速操作。
        """

        try:
            status = self._rpc.tell_status(task.gid, keys=["status"])
        except ConnectionError:
            # RPC 整体断开不能伪装成单个旧 GID，调用方仍需向用户报告真实引擎错误。
            return False
        except RuntimeError:
            # tellStatus 对已被 aria2 清理的 GID 会返回 RPC 错误；该任务已不可能再
            # 接受解除限速操作，跳过即可。
            return True
        return str(status.get("status", "")).lower() not in ("active", "waiting")

    def _emit_task_failed_later(self, task):
        """在当前下载提交调用返回后再通知任务失败。

        参数 task 是未能提交或已被撤销的 DownloadTask。返回值：无。
        副作用：在下一轮 Qt 事件循环发射 taskFailed。多文件下载调用方会在 download()
        返回后登记当前子文件名称；延迟通知可避免失败回调重入并错误推进两次队列。
        """

        QTimer.singleShot(0, lambda failed_task=task: self.taskFailed.emit(failed_task))

    def _fail_tasks_after_rpc_disconnect(self, error):
        """将本地 RPC 断开影响的任务统一结束为失败。

        参数：error 是底层 RPC 连接异常，用于生成可操作的失败原因。
        返回值：无。
        副作用：停止轮询和 aria2 子进程，把 active/waiting/paused 任务改为 error 并发射
        taskFailed。不能把本机引擎中断误当成下载地址或代理失败，否则页面会继续切换联网
        通道，最终留下无法暂停或恢复的假下载状态。
        """
        if self._rpc is None:
            return
        self._rpc = None
        self._stop_poll_worker()
        reason = str(error)
        for task in self._tasks.values():
            if task.status not in ("active", "waiting", "paused"):
                continue
            task.status = "error"
            task.download_speed = 0
            task.error_message = self._rpc_disconnect_message(error)
            self.taskFailed.emit(task)
        # RPC 已拒绝连接时 aria2 已失去服务能力。主动清理残留子进程，下一次下载走完整的
        # 启动和端口检查流程，不能继续持有一个 is_ready 失真的旧客户端。
        self._process_manager.stop()
        self.engineError.emit(f"下载引擎连接中断，已将当前下载标记为失败：{reason}")
        self._queue_activity_changed()

    def _should_fail_for_rpc_error(self, error):
        """判断 RPC 异常是否能确认 aria2 已失效。

        参数：error 是底层 RPC ConnectionError。
        返回值：True 时当前任务必须失败；False 时表示请求超时等暂时无响应，应该保留任务。
        副作用：无。
        调用限制：不能仅凭 ConnectionError 类型失败任务。大文件预分配或虚拟磁盘短暂卡住
        时会产生 timed out，但 aria2 进程和下载任务仍可能继续运行。
        """
        message = str(error).lower()
        refused_markers = (
            "winerror 10061",
            "actively refused",
            "积极拒绝",
            "connection refused",
        )
        if any(marker in message for marker in refused_markers):
            return True
        return not self._process_manager.is_running

    @staticmethod
    def _rpc_disconnect_message(error):
        """返回确认引擎已中断时的统一任务失败提示。"""
        return (
            f"下载引擎连接中断：{error}。"
            "请重新点击下载，WinBox 会重新启动下载引擎。"
        )

    def _report_transient_rpc_error(self, operation, error, force=False):
        """提示 aria2 暂时无响应，但不修改任务和引擎状态。

        参数：operation 是当前动作名称；error 是超时等连接异常；force 表示用户主动操作时
        立即提示。返回值：无。副作用：最多每 5 秒发射一次 engineError，避免轮询刷屏。
        """
        now = time.monotonic()
        if not force and now - self._last_transient_rpc_error_at < 5:
            return
        self._last_transient_rpc_error_at = now
        self.engineError.emit(
            f"下载引擎暂时无响应，{operation}未完成：{error}。"
            "任务和断点续传已保留，请等待磁盘繁忙结束后再操作。"
        )

    # ---- 内部方法 ----

    def _find_task(self, gid_or_software_id):
        """根据 GID 或软件 UUID 查找 DownloadTask。"""
        if gid_or_software_id in self._tasks:
            return self._tasks[gid_or_software_id]
        if gid_or_software_id in self._tasks_by_software:
            return self._tasks_by_software[gid_or_software_id]
        return None

    def _remove_task(self, gid):
        """从内部字典中移除任务记录。"""
        task = self._tasks.pop(gid, None)
        if task:
            self._tasks_by_software.pop(task.software_id, None)
            self._rebalance_task_download_limits()
            self._sync_poll_worker_gids()

    def _queue_activity_changed(self, *args):
        """合并同一轮下载状态变化，向运行时报告最新忙闲状态。

        参数：args 兼容 Qt 信号携带的任务或错误文本，不参与计算。
        返回值：无。
        副作用：在下一轮 Qt 事件循环发射 activityChanged，不修改下载任务。
        """
        if self._activity_change_pending:
            return
        self._activity_change_pending = True
        QTimer.singleShot(0, self._emit_activity_changed)

    def _emit_activity_changed(self):
        """发射合并后的下载活动状态通知。"""
        self._activity_change_pending = False
        self.activityChanged.emit()

    def _cancel_idle_shutdown(self):
        """取消 aria2 空闲关闭倒计时。

        调用约定：任何新任务、恢复任务或显式启动引擎前调用。
        副作用：仅停止本服务持有的单次 QTimer，不修改任务或 aria2 进程状态。
        """
        if self._idle_shutdown_timer.isActive():
            self._idle_shutdown_timer.stop()

    def _schedule_idle_shutdown_if_possible(self):
        """在没有可继续的下载任务时延迟关闭 aria2。

        暂停任务也属于可继续任务，因此会阻止自动关闭，确保用户仍能恢复下载。
        终态任务保留在内存中供页面展示，但不会阻止释放 aria2 子进程。
        """
        if not self._process_manager.is_running:
            self._cancel_idle_shutdown()
            return
        if self.active_tasks:
            self._cancel_idle_shutdown()
            return
        if not self._idle_shutdown_timer.isActive():
            self._idle_shutdown_timer.start(IDLE_SHUTDOWN_DELAY_MS)

    def _stop_if_idle(self):
        """空闲倒计时结束后再次确认任务状态，再安全释放 aria2。

        计时期间可能有新任务入队；因此不能直接 stop，必须二次检查。
        副作用：条件满足时停止 RPC 轮询和 aria2c.exe，终态下载记录仍保留给界面读取。
        """
        if self.active_tasks or not self._process_manager.is_running:
            return
        self.stop()

    def _on_rpc_ready(self):
        """RPC 连接就绪后初始化 RPC 客户端并启动后台轮询器。"""
        config = self.download_manager.load()
        rpc_host = config.get("aria2_rpc", "host", fallback="127.0.0.1")
        rpc_port = config.get("aria2_rpc", "port", fallback="6800")
        rpc_secret = config.get("aria2_rpc", "secret", fallback="")
        self._rpc = Aria2RpcClient(
            host=rpc_host,
            port=int(rpc_port),
            secret=rpc_secret,
        )
        self._load_configured_total_download_limit()
        self._start_poll_worker()
        self.engineReady.emit()

    def _on_process_crashed(self, message):
        """处理 aria2 进程崩溃。"""
        self._task_commands.close_proxy_bridges()
        was_ready = self._rpc is not None
        if was_ready:
            # 运行中的进程崩溃与 RPC 轮询被拒绝本质相同：已提交任务不再可控，必须立即
            # 进入失败状态，不能保留"下载中"让用户点击暂停或恢复。
            self._fail_tasks_after_rpc_disconnect(ConnectionError(f"aria2 进程异常：{message}"))
        else:
            self._rpc = None
            self._stop_poll_worker()
            self.engineError.emit(f"aria2 进程异常：{message}")
            # 下载页只对"尚未就绪时"的失败清空启动等待队列。运行中意外退出仍由
            # engineStartFailed 清空等待队列，避免一直显示"正在启动下载引擎"。
            self.engineStartFailed.emit(str(message))

    def _on_process_stopped(self):
        """处理 aria2 进程正常停止。"""
        self._task_commands.close_proxy_bridges()
        self._rpc = None
        self._stop_poll_worker()

    # ---- 后台轮询器生命周期 ----

    def _start_poll_worker(self):
        """在独立 QThread 中启动 aria2 状态轮询器。

        主要作用：把 tellStatus RPC 从主线程移到后台线程，避免磁盘繁忙时 UI 卡死。
        返回值：无。
        副作用：委托 Aria2PollCoordinator 创建线程和 worker；轮询结果通过已连接的信号
        回到主线程更新任务模型。调用限制：仅在 _on_rpc_ready 中调用；重复调用安全。
        """
        self._poll_coordinator.start(self._rpc)

    def _sync_poll_worker_gids(self):
        """把当前需要轮询的 GID 列表发送给后台轮询器。

        主要作用：任务增删后更新 worker 的查询目标。
        返回值：无。
        副作用：通过信号跨线程更新 worker 的 GID 列表。
        """
        gids = [
            task.gid for task in self._tasks.values()
            if not task.is_terminal() and task.gid
        ]
        self._poll_coordinator.update_gids(gids)

    def _stop_poll_worker(self):
        """停止后台轮询器并等待线程结束。

        主要作用：引擎停止、崩溃或任务全部结束时释放轮询线程资源。
        返回值：无。
        副作用：委托 Aria2PollCoordinator 在 worker 线程停止计时器并回收 QThread。
        调用限制：不能在 worker 所在线程中调用（当前下载器仅在主线程调用）。
        """
        self._poll_coordinator.stop()

    def _on_poll_worker_task_error(self, gid, message):
        """处理轮询器报告的单任务 RPC 错误（如 GID 无效）。

        参数：gid 是出错的任务 GID；message 是底层 RuntimeError 描述。
        返回值：无。
        副作用：移除该任务记录并发射 engineError，不影响其他任务的轮询。
        """
        task = self._tasks.get(gid)
        if task is not None:
            self._remove_task(gid)
            self.engineError.emit(f"任务 {gid} 状态查询失败：{message}")

    def _on_poll_worker_connection_error(self, message):
        """处理轮询器报告的 RPC 连接错误（端口拒绝或超时）。

        参数：message 是底层异常描述。
        返回值：无。
        副作用：区分"引擎已失效"和"暂时无响应"，分别走失败流程或保留任务等待重试。
        """
        error = ConnectionError(message)
        if self._should_fail_for_rpc_error(error):
            self._fail_tasks_after_rpc_disconnect(error)
        else:
            self._report_transient_rpc_error("读取下载进度", error)

    def _update_tasks_from_list(self, status_list):
        """用 aria2 返回的状态列表更新本地任务状态。"""
        for item in status_list:
            gid = item.get("gid", "")
            task = self._tasks.get(gid)
            if task is None:
                continue

            old_status = task.status
            task.update_from_status(item)

            if task.status != old_status:
                if task.status == "complete":
                    self.taskCompleted.emit(task)
                    self._rebalance_task_download_limits()
                elif task.status == "error":
                    task.engine_diagnostic = self._process_manager.failure_details(task.url, task.created_at)
                    logging.getLogger("winbox.download").error(
                        "aria2 gid=%s code=%s received=%s/%s: %s\n%s",
                        task.gid, task.error_code, task.completed_length, task.total_length,
                        task.error_message, task.engine_diagnostic or "[no matching engine output captured]",
                    )
                    if item.get("_winbox_range_incompatible") and not task.options.get(STREAM_FLAG):
                        task.options.update(single_stream_options())
                        key = (task.software_id, task.url)
                        self._stream_resources[key] = True
                        self._stream_resources.move_to_end(key)
                        while len(self._stream_resources) > 256:
                            self._stream_resources.popitem(last=False)
                        logging.getLogger("winbox.download").warning(
                            "%s：服务器不支持分段下载，已自动切换为单连接并从头下载。", task.software_name,
                        )
                        task.status = "waiting"
                        self.taskStatusChanged.emit(task)
                        self._retry_task(task)
                    elif task.retry_count < task.max_retries and not self._is_non_retryable_error(task):
                        task.retry_count += 1
                        task.status = "waiting"
                        self.taskStatusChanged.emit(task)
                        self._retry_task(task)
                    else:
                        self.taskFailed.emit(task)
                        self._rebalance_task_download_limits()
                elif task.status == "removed":
                    self.taskRemoved.emit(task)
                    self._rebalance_task_download_limits()
                else:
                    self.taskStatusChanged.emit(task)
                self._queue_activity_changed()
            else:
                self.taskStatusChanged.emit(task)

        # 检查是否所有任务都已结束，发射 allTasksCompleted 并触发空闲关闭
        remaining = [t for t in self._tasks.values() if not t.is_terminal()]
        if not remaining:
            self.allTasksCompleted.emit()
            self._schedule_idle_shutdown_if_possible()

    def _retry_task(self, task, restart_paused=False):
        """重试失败的任务。"""
        if not self._rpc:
            return
        try:
            self._task_commands.remove(self._rpc, task)
        except (ConnectionError, RuntimeError):
            if restart_paused:
                raise
        self._remove_task(task.gid)

        try:
            attempt_started = time.monotonic()
            new_gid = self._task_commands.submit(self._rpc, task)
            task.gid = new_gid
            task.status = "active"
            task.error_message = ""
            task.error_code = ""
            task.engine_diagnostic = ""
            task.completed_length = 0
            task.total_length = 0
            task.download_speed = 0
            task.progress = 0
            task.progress_percent = 0.0
            task.created_at = attempt_started
            task.last_progress_at = task.created_at
            task.last_completed_length = 0
            self._tasks[new_gid] = task
            self._tasks_by_software[task.software_id] = task
            self._sync_poll_worker_gids()
            self._rebalance_task_download_limits()
            self.taskAdded.emit(task)
        except (ConnectionError, RuntimeError) as exc:
            task.status = "error"
            task.error_message = f"重试失败：{exc}"
            self.taskFailed.emit(task)

    def _is_non_retryable_error(self, task):
        """判断 aria2 错误是否不应该重试。

        当前场景：目标文件已存在但没有对应的 .aria2 控制文件时，aria2 拒绝继续。
        这种错误即使重试也永远失败，应当立即停止重试并通知上层。
        """
        if not task.error_message:
            return False
        msg = task.error_message.lower()
        return "control file" in msg and "does not exist" in msg

    def _mark_task_stalled(self, task):
        """把长期 0 进度任务转为失败状态。

        aria2 在某些代理/直连网络组合下会把任务保持为 active，
        但 totalLength、completedLength、downloadSpeed 长期全是 0。
        如果不主动失败，软件下载页就永远等不到 taskFailed，
        用户也无法在状态栏选择重试或切换代理。
        """
        try:
            if self._rpc and task.gid:
                self._rpc.remove(task.gid, force=True)
        except Exception:
            pass
        task.status = "error"
        task.error_message = (
            f"下载连接 {NO_PROGRESS_TIMEOUT_SECONDS} 秒内没有任何进度，"
            "可能是当前联网通道无法访问该下载地址。"
        )
        if task.retry_count < task.max_retries:
            task.retry_count += 1
            task.status = "waiting"
            self.taskStatusChanged.emit(task)
            self._retry_task(task)
        else:
            self.taskFailed.emit(task)
            self._rebalance_task_download_limits()
