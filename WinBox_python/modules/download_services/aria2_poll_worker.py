"""aria2 状态轮询后台任务。

主要作用：把可能等待磁盘或网络的 tellStatus RPC 从 Qt 主线程移到专用线程。
输入参数：构造时传入已创建的 Aria2RpcClient；通过 set_gids() 更新待查询 GID。
返回值：通过 statusReady、taskError 和 connectionError 信号返回结果。
副作用：后台线程会周期性访问 aria2 RPC，不直接修改 UI 或 DownloadTask。
调用限制：调用方必须在所属 QThread 启动后使用；停止时不应在主线程等待 RPC 返回。
"""

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from .range_fallback import annotate_range_failure


class Aria2PollWorker(QObject):
    """在独立 Qt 线程中轮询 aria2 下载状态。"""

    statusReady = Signal(object)
    taskError = Signal(str, str)
    connectionError = Signal(str)

    def __init__(self, rpc, interval_ms=800):
        super().__init__()
        self.rpc = rpc
        self.interval_ms = interval_ms
        self._gids = []
        self._range_checked = set()
        self._timer = None
        self._polling = False
        self._stopping = False

    @Slot()
    def start(self):
        """创建线程内定时器并开始轮询。"""
        self._stopping = False
        self._timer = QTimer(self)
        self._timer.setInterval(self.interval_ms)
        self._timer.timeout.connect(self.poll_once)
        self._timer.start()

    @Slot(list)
    def set_gids(self, gids):
        """更新下一轮需要查询的任务 GID。"""
        self._gids = [str(gid) for gid in gids if gid]
        self._range_checked.intersection_update(self._gids)

    @Slot()
    def stop(self):
        """停止后续轮询，不等待正在进行的 urllib 请求。"""
        self._stopping = True
        if self._timer is not None:
            self._timer.stop()

    @Slot()
    def poll_once(self):
        """查询当前任务状态并发射结果。

        每轮只允许一个请求批次运行，避免 aria2 或磁盘繁忙时堆积 RPC 请求。
        """
        if self._stopping or self._polling or not self._gids:
            return
        self._polling = True
        try:
            for gid in list(self._gids):
                if self._stopping:
                    break
                try:
                    status = self.rpc.tell_status(
                        gid,
                        keys=[
                            "gid",
                            "status",
                            "totalLength",
                            "completedLength",
                            "downloadSpeed",
                            "errorCode",
                            "errorMessage",
                        ],
                    )
                    if status.get("status") == "error" and gid not in self._range_checked:
                        self._range_checked.add(gid)
                        status = annotate_range_failure(self.rpc, status)
                    self.statusReady.emit([status])
                except RuntimeError as exc:
                    self.taskError.emit(gid, str(exc))
                except ConnectionError as exc:
                    self.connectionError.emit(str(exc))
                    break
        finally:
            self._polling = False
