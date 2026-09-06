"""独立信号管理服务，借用常驻抓包服务的任务槽和 worker 所有权。"""

from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import QObject, Signal, Slot

from modules.capture_services.openwrt.signal_manager import RouterSignalManager, SignalError
from modules.capture_services.openwrt.signal_models import SignalFailure, SignalSnapshot


class RouterSignalService(QObject):
    """主线程入口及快照所有者；执行器只在现有 worker 内运行。

    owner 是 CaptureService；复用其连接、互斥、取消和退出生命周期。
    信号只包含白名单模型和安全摘要，不暴露原始配置。
    """

    snapshotChanged = Signal(object)
    messageGenerated = Signal(str, str)

    def __init__(self, owner):
        """装配协作者并订阅连接状态；不执行远程命令。"""
        super().__init__(owner)
        self.owner = owner
        self.manager = RouterSignalManager(owner.openwrt_backend.command_runner)
        self.snapshot = SignalSnapshot()
        self.messages = []
        self._active = False
        self.dependencies_missing = False
        owner.openwrtSnapshotChanged.connect(self._connection_changed)

    @property
    def active(self):
        """返回本模块是否有正在运行的后台核实任务，无副作用。"""
        return bool(self._active)

    @Slot(object)
    def _connection_changed(self, snapshot):
        """同步连接和互斥状态；其他任务执行后要求重新读取，防止陈旧操作。"""
        connected = snapshot.connection_state.value == "connected"
        busy = snapshot.task_state not in {"idle", "failed"}
        if not connected:
            self.snapshot = SignalSnapshot(connected=False, busy=busy)
        else:
            self.snapshot = replace(
                self.snapshot, connected=True, busy=busy,
                stale=self.snapshot.stale or (busy and not self._active),
            )
        self.snapshotChanged.emit(self.snapshot)

    def refresh(self):
        """主线程申请只读刷新；返回是否占用任务槽并启动后台工作。"""
        return self._start(None)

    def change(self, section, enabled, confirmed=False):
        """主线程确认后申请单行启停；拒绝过期、未知行和未确认请求。"""
        row = next((r for r in self.snapshot.inventory.rows if r.section == section), None)
        if not confirmed or self.snapshot.stale or row is None or row.reason:
            return False
        if type(enabled) is not bool or enabled == (not row.disabled):
            return False
        return self._start((section, enabled))

    def cancel(self):
        """仅取消本模块任务；返回是否发出请求，不阻塞或强制杀线程。"""
        return self.owner.cancel_openwrt_task() if self._active else False

    def install_dependencies(self):
        """主线程确认后安装信号依赖；装完自动重读，按钮只由快照回放变化。"""
        return self._start(("__install__",))

    def _start(self, request):
        """借用现有 worker 生命周期；页面销毁后仍由常驻服务持有任务。

        request 为 None=只读刷新，("__install__",)=安装依赖，
        (section, enabled)=单行启停。SignalError 转结构化结果，
        错误码才能穿过 worker 的字符串通道回到主线程。
        """
        if self.owner._shutting_down or not self.snapshot.connected or self.owner.task_controller.busy:
            return False
        self._active = True
        session_id = uuid4().hex
        event = self.owner.task_controller.begin("signal_management", session_id)
        if event is None:
            self._active = False
            return False
        inventory = self.snapshot.inventory
        if request is None:
            operation = self._guarded(self.manager.read)
            success_slot = self._succeeded
            detail = "正在读取或核实无线配置。"
        elif request == ("__install__",):
            operation = self._guarded(self.manager.install_dependencies)
            success_slot = self._install_succeeded
            detail = "正在安装信号依赖，完成后自动重新读取。"
        else:
            operation = self._guarded(
                lambda cancel: self.manager.change(inventory, request[0], request[1], cancel)
            )
            success_slot = self._succeeded
            detail = "正在读取或核实无线配置。"
        self.snapshot = replace(self.snapshot, stale=True, detail=detail)
        self.snapshotChanged.emit(self.snapshot)
        self.owner._start_openwrt_worker(session_id, operation, event, success_slot, self._failed)
        return True

    @staticmethod
    def _guarded(operation):
        """把 SignalError 转成结果对象；未知异常仍走 worker 失败通道。"""

        def run(cancel_event):
            try:
                return operation(cancel_event)
            except SignalError as exc:
                return SignalFailure(exc.code, str(exc))

        return run

    @Slot(object)
    def _succeeded(self, result):
        """仅在后台返回核实结果后替换清单，不提前翻转按钮。"""
        if isinstance(result, SignalFailure):
            self._finish_failed(result.code, result.message)
            return
        self.snapshot = replace(self.snapshot, inventory=result, stale=False, detail="无线配置与运行状态已核实。")
        self.dependencies_missing = False
        self._message(self.snapshot.detail, "success")
        self.owner.task_controller.finish()
        self._active = False
        self.snapshotChanged.emit(self.snapshot)

    @Slot(object)
    def _install_succeeded(self, result):
        """依赖装完复测通过后自动重读；失败走结构化失败分支。"""
        if isinstance(result, SignalFailure):
            self._finish_failed(result.code, result.message)
            return
        self.dependencies_missing = False
        detail = "信号依赖已安装并通过核验，正在重新读取无线配置。"
        self.snapshot = replace(self.snapshot, stale=True, detail=detail)
        self._message(detail, "success")
        self.owner.task_controller.finish()
        self._active = False
        self.snapshotChanged.emit(self.snapshot)
        if not self.refresh():
            self._message("依赖已装好，但任务槽被占用，请稍后手动点刷新信号列表。", "warning")

    @Slot(str, str)
    def _failed(self, summary, detail):
        """失败保留旧清单并锁定操作；不把未确认执行结果当作成功。"""
        self._finish_failed("", summary)

    def _finish_failed(self, code, summary):
        """统一失败收尾；只有缺依赖才点亮安装入口，其他失败不误导。"""
        self.snapshot = replace(self.snapshot, stale=True, detail=summary)
        self.dependencies_missing = bool(code == "dependencies")
        self._message(summary, "error")
        self.owner.task_controller.finish(failed=True)
        self._active = False
        self.snapshotChanged.emit(self.snapshot)

    def _message(self, text, level):
        """保存有限条独立消息用于页面重建回放；不写配置文件。"""
        self.messages = (self.messages + [(text, level)])[-100:]
        self.messageGenerated.emit(text, level)
