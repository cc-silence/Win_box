"""无线设置后台入口，复用公共连接、任务互斥和线程收尾。"""
from dataclasses import replace
from uuid import uuid4
from PySide6.QtCore import QObject, Qt, Signal, Slot
from .openwrt.wireless_setup_manager import WirelessSetupManager
from .openwrt.wireless_setup_models import WirelessState, WirelessTaskResult


class WirelessSetupService(QObject):
    """常驻状态不含密码，页面释放不妨碍后台恢复。"""
    snapshotChanged = Signal(object)
    completed = Signal(object)
    _checkRequested = Signal()

    def __init__(self, signals):
        super().__init__(signals)
        self.signals, self.owner = signals, signals.owner
        self.manager = WirelessSetupManager(self.owner.openwrt_backend.command_runner)
        self.snapshot = WirelessState()
        self.active = self._pending = self._enabled = False
        self._identity = None
        self._checkRequested.connect(self._auto_check, Qt.QueuedConnection)
        self.owner.openwrtSnapshotChanged.connect(self._connection_changed)
        self.owner.task_controller.stateChanged.connect(self._task_changed)
        self.signals.snapshotChanged.connect(self._inventory_changed)

    def enable(self):
        """第一次开页请求检测；已有任务时等待释放。"""
        self._enabled = True
        if self.snapshot.environment is None:
            self._pending = True
            self._checkRequested.emit()

    def _connection_changed(self, state):
        identity = self._connection_identity() if state.connection_state.value == "connected" else None
        if identity is self._identity:
            return
        self._identity = identity
        self.manager._proof = None
        self.snapshot = WirelessState()
        self.snapshotChanged.emit(self.snapshot)
        self._pending = self._enabled and identity is not None
        self._checkRequested.emit()

    def _inventory_changed(self, snapshot):
        """无线内容确实变化后重新检测，普通刷新不产生检测循环。"""
        env = self.snapshot.environment
        revision = snapshot.inventory.revision
        if (not self.active and snapshot.connected and not snapshot.busy and not snapshot.stale and
                env and env.ready and len(revision) == 64 and env.data["revision"][:64] != revision):
            self.snapshot = replace(self.snapshot, environment=None, detail="无线配置已变化，正在重新检测。")
            self.snapshotChanged.emit(self.snapshot)
            self._pending = self._enabled
            self._checkRequested.emit()

    def _task_changed(self, state, _kind, _session):
        if state in ("idle", "failed") and self._pending:
            self._checkRequested.emit()

    @Slot()
    def _auto_check(self):
        if self._pending and not self.owner.task_controller.busy and self.signals.snapshot.connected:
            self._pending = False
            self.check()

    def _connection_identity(self):
        ssh = self.owner.openwrt_backend.command_runner.ssh_client
        return getattr(ssh, "_client", ssh)

    def needs_verification(self, request):
        """只向页面返回是否需要重验，不公开验证凭据内部结构。"""
        import time
        proof = self.manager._proof
        return (not request.section or bool(request.password)) and (
            not proof or proof[0] != request.verification or proof[2] != self.manager._digest(request) or time.monotonic() > proof[3])

    def check(self):
        return self._start("inspect", lambda cancel, message: self.manager.inspect(cancel))

    def install(self, approved):
        device = self.owner.openwrt_backend.snapshot.device
        return self._start("install", lambda cancel, message: self.manager.install(tuple(approved), device, cancel, message))

    def scan(self, seconds):
        return self._start("scan", lambda cancel, message: self.manager.scan(seconds, cancel, message))

    def verify(self, network, password):
        return self._start("verify", lambda cancel, message: self.manager.verify(network, password, cancel, message))

    def save(self, request):
        return self._start("save", lambda cancel, message: self.manager.save(request, cancel, message))

    def cancel(self):
        """仅取消自己的任务，恢复仍由后台线程负责。"""
        return self.owner.cancel_openwrt_task() if self.active else False

    def _start(self, action, operation):
        if self.active or self.owner._shutting_down or not self.signals.snapshot.connected or self.owner.task_controller.busy:
            return False
        self.active = True
        identity = self._connection_identity()
        self._identity = identity
        session = uuid4().hex
        event = self.owner.task_controller.begin("wireless_setup", session)
        if event is None:
            self.active = False
            return False
        self.snapshot = replace(self.snapshot, busy=True, action=action)
        self.snapshotChanged.emit(self.snapshot)

        def run(cancel, message=None):
            try:
                return WirelessTaskResult(action, operation(cancel, message or (lambda *_: None)))
            except (ValueError, InterruptedError) as exc:
                return WirelessTaskResult(action, error=str(exc))
            except Exception as exc:
                from .openwrt.signal_manager import SignalError
                safe = str(exc) if isinstance(exc, SignalError) else "无线任务执行失败，请检查连接和组件后重试。"
                return WirelessTaskResult(action, error=safe)

        def finished(result):
            valid = self._connection_identity() is identity and self.signals.snapshot.connected
            self.owner.task_controller.finish(failed=bool(result.error))
            self.active = False
            self.snapshot = replace(self.snapshot, busy=False, action="")
            if valid:
                if not result.error and action in ("inspect", "install"):
                    env = result.value
                    detail = "无线设置环境已就绪。" if env.ready else "；".join((*env.issues, "缺少组件：" + "、".join(env.missing) if env.missing else "")).strip("；")
                    self.snapshot = replace(self.snapshot, environment=env, detail=detail)
                elif not result.error and action == "scan":
                    self.snapshot = replace(self.snapshot, networks=result.value, detail="扫描完成，共发现 %d 个接入点。" % len(result.value))
                elif not result.error and action == "save":
                    self.snapshot = replace(self.snapshot, environment=None, detail="设置已保存，正在重新检测。")
                    self._pending = True
                    self._checkRequested.emit()
                elif result.error:
                    self.snapshot = replace(self.snapshot, detail=result.error)
                self.snapshotChanged.emit(self.snapshot)
                self.completed.emit(result)
                if result.error:
                    self.signals._message(result.error, "error")
            else:
                self.manager._proof = None
                self.snapshot = WirelessState()
                self.snapshotChanged.emit(self.snapshot)

        self.owner._start_openwrt_worker(session, run, event, finished,
            lambda *_: finished(WirelessTaskResult(action, error="无线任务异常结束，请重新检查设备。")),
            None, self.signals._forward_worker_message)
        return True
