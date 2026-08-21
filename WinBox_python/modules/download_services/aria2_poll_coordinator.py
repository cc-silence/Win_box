"""aria2 状态轮询线程协调器。

主要作用：持有 QThread、Aria2PollWorker 和跨线程 GID 更新信号。
Aria2Downloader 只连接本模块的状态和错误信号，并维护 DownloadTask 模型；本模块不访问
任务字典、不执行重试、不创建界面。
"""

from PySide6.QtCore import QObject, QMetaObject, QThread, Qt, Signal

from modules.download_services.aria2_poll_worker import Aria2PollWorker


class Aria2PollCoordinator(QObject):
    """管理一个 aria2 RPC 轮询线程的创建、更新和安全停止。"""

    status_ready = Signal(object)
    task_error = Signal(str, str)
    connection_error = Signal(str)
    _gids_update_requested = Signal(list)

    def __init__(self, interval_ms, parent=None):
        """初始化轮询协调器，不创建线程。

        参数：interval_ms 是轮询周期；parent 是 Qt 父对象。返回值：无。
        副作用：只保存配置和空线程引用，首次 start() 才创建 worker。
        """

        super().__init__(parent)
        self._interval_ms = interval_ms
        self._thread = None
        self._worker = None

    @property
    def is_running(self):
        """返回轮询线程是否存在且仍在运行，只供运行时诊断使用。"""

        return self._thread is not None and self._thread.isRunning()

    def start(self, rpc):
        """为已就绪的 RPC 客户端启动一个新的轮询线程。

        参数：rpc 是 Aria2RpcClient。返回值：无。
        副作用：会停止旧线程、创建 QThread 和 Aria2PollWorker，并将 worker 信号转发到
        本协调器。重复调用安全，旧 worker 会在新 worker 启动前释放。
        """

        self.stop()
        if rpc is None:
            return
        self._thread = QThread(self)
        self._worker = Aria2PollWorker(rpc, interval_ms=self._interval_ms)
        self._worker.moveToThread(self._thread)
        thread = self._thread
        worker = self._worker
        thread.started.connect(worker.start)
        self._gids_update_requested.connect(self._worker.set_gids)
        worker.statusReady.connect(self.status_ready)
        worker.taskError.connect(self.task_error)
        worker.connectionError.connect(self.connection_error)
        # 旧线程的 finished 可能在下一轮事件循环才到达；必须携带对象身份，不能误清理
        # 已经启动的新轮询器引用。
        thread.finished.connect(
            lambda finished_thread=thread, finished_worker=worker:
            self._cleanup_finished_thread(finished_thread, finished_worker)
        )
        thread.start()

    def update_gids(self, gids):
        """把当前待轮询 GID 列表安全发送到 worker 线程。

        参数：gids 是字符串 GID 列表。返回值：无。
        副作用：通过 Qt queued signal 更新 worker；未启动时发射无害，不保存历史任务。
        """

        self._gids_update_requested.emit([str(gid) for gid in gids if gid])

    def stop(self):
        """停止 worker 并等待线程结束。

        返回值：无。副作用：在 worker 所在线程调用 stop、退出并释放 QThread。调用方必须
        位于主线程；超时后保留现有 terminate 兜底，避免 aria2 RPC 卡死时阻塞应用退出。
        """

        worker = self._worker
        thread = self._thread
        self._worker = None
        self._thread = None
        if worker is not None and thread is not None and thread.isRunning():
            try:
                self._gids_update_requested.disconnect(worker.set_gids)
            except RuntimeError:
                pass
            QMetaObject.invokeMethod(worker, "stop", Qt.QueuedConnection)
            thread.quit()
            thread.wait(2000)
            if thread.isRunning():
                thread.terminate()
                thread.wait(500)
        if worker is not None:
            worker.deleteLater()
        if thread is not None:
            thread.deleteLater()

    def _cleanup_finished_thread(self, finished_thread, finished_worker):
        """处理意外结束的线程，只清理当前仍持有的同一组对象。

        参数：finished_thread/finished_worker 是 finished 信号所属对象。
        返回值：无。副作用：仅当它们仍是当前轮询器时才清空引用并延迟释放对象。
        """

        if self._thread is not finished_thread:
            return
        worker = finished_worker
        thread = finished_thread
        self._worker = None
        self._thread = None
        if worker is not None:
            worker.deleteLater()
        if thread is not None:
            thread.deleteLater()
