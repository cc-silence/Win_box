"""更新页扫描调度：一轮在跑、仅保留最新请求，线程真实结束后才发布结果。"""
import logging
from threading import Event

from PySide6.QtCore import QObject, Qt, Signal, Slot

from .update_package_scan_worker import UpdatePackageScanWorker


class UpdatePackageScanController(QObject):
    """主线程管理输入、请求代数和 worker 所有权；后台不接触 prepare_input。"""
    resultReady = Signal(object)
    failed = Signal(str)
    activityChanged = Signal()
    idle = Signal()

    def __init__(self, prepare_input, parent=None, *, timeout_seconds=30.0, worker_factory=None):
        super().__init__(parent)
        self._prepare_input = prepare_input
        self._timeout_seconds = timeout_seconds
        self._worker_factory = worker_factory or UpdatePackageScanWorker
        self._thread = None
        self._cancel_event = None
        self._outcome = None
        self._start_error = ''
        self._generation = 0
        self._running_generation = 0
        self._pending = False
        self._preparing = False
        self._closing = False

    @property
    def active(self):
        """从输入准备到 thread.finished 收尾均视为忙碌，含合并中的后续请求。"""
        return self._thread is not None or self._pending or self._preparing

    @Slot()
    def request(self):
        """作废旧结果；当前线程退出后仅执行最后一次请求，不积累工作线程。"""
        if self._closing:
            return
        self._generation += 1
        self._pending = True
        if self._cancel_event is not None:
            self._cancel_event.set()
        if self._thread is None and not self._preparing:
            self._start_latest()

    def _start_latest(self):
        """主线程获取最新快照，然后创建一个只接收数据和取消事件的 worker。"""
        self._pending = False
        generation = self._generation
        self._preparing = True
        self.activityChanged.emit()
        thread = None
        try:
            scan_input = self._prepare_input()
            if self._closing or generation != self._generation:
                return
            cancel_event = Event()
            thread = self._worker_factory(scan_input, cancel_event, self._timeout_seconds)
            thread.setParent(self)
            thread.completed.connect(self._save_outcome, Qt.QueuedConnection)
            thread.finished.connect(self._on_thread_finished, Qt.QueuedConnection)
            thread.finished.connect(thread.deleteLater)
            self._thread = thread
            self._cancel_event = cancel_event
            self._running_generation = generation
            self._outcome = None
            self._start_error = ''
            thread.start()
        except Exception as exc:
            logging.getLogger('winbox.update').exception('Preparing update scan failed')
            message = f'准备更新包扫描失败：{exc}。原列表已保留。'
            if thread is not None and (thread.isRunning() or thread.isFinished()):
                # 即使包装后的 start 在启动后抛错，也必须等真实 finished 再释放。
                self._cancel_event.set()
                self._start_error = message
            else:
                if thread is not None:
                    thread.deleteLater()
                self._thread = self._cancel_event = self._outcome = None
                if generation == self._generation and not self._closing:
                    self.failed.emit(message)
        finally:
            self._preparing = False
            if self._thread is None:
                if self._pending and not self._closing:
                    self._start_latest()
                else:
                    self._notify_finished()

    @Slot(object)
    def _save_outcome(self, outcome):
        """只暂存结果；即使 run 尚未返回，active 也不能提前变为 False。"""
        self._outcome = outcome

    @Slot()
    def _on_thread_finished(self):
        """释放本轮引用，再启动最新请求或把有效结果交给主线程渲染。"""
        outcome = self._outcome
        start_error = self._start_error
        valid = self._running_generation == self._generation and not self._closing
        self._thread = self._cancel_event = self._outcome = None
        self._start_error = ''
        if self._pending and not self._closing:
            self._start_latest()
            return
        try:
            if valid:
                if start_error:
                    self.failed.emit(start_error)
                elif outcome is None:
                    self.failed.emit('扫描线程已退出但未返回结果，原列表已保留。')
                elif outcome.error:
                    self.failed.emit(outcome.error)
                elif not outcome.cancelled:
                    self.resultReady.emit(outcome.result)
        finally:
            self._notify_finished()

    def _notify_finished(self):
        self.activityChanged.emit()
        if not self.active:
            self.idle.emit()

    @Slot()
    def cancel(self):
        """取消当前轮和待执行请求；线程结束前继续持有资源，不同步等待。"""
        self._generation += 1
        self._pending = False
        if self._cancel_event is not None:
            self._cancel_event.set()

    @Slot()
    def shutdown(self):
        """永久停止接受扫描请求；idle 信号表示线程已真实结束，可安全退出。"""
        self._closing = True
        self.cancel()
        if not self.active:
            self.idle.emit()
