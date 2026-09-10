"""OpenWrt 抓包依赖安装编排；借用常驻服务的任务槽与 worker，不进大文件。"""

from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import QObject, Slot

from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
from modules.capture_services.openwrt.models import CaptureProgress, CaptureTaskType
from modules.capture_services.openwrt.signal_package_feed import default_cache_dir


class OpenWrtDependencyService(QObject):
    """主线程入口；执行器只在现有 worker 内运行，播报进设置信息窗。

    owner 是 CaptureService；复用其连接、互斥、取消和退出生命周期。
    依赖标签回写常驻后端快照，页面只订阅快照。
    """

    def __init__(self, owner):
        """装配协作者；不执行远程命令。"""
        super().__init__(owner)
        self.owner = owner
        self.manager = OpenWrtDependencyManager(owner.openwrt_backend.command_runner)
        self._active = False

    @property
    def active(self):
        """返回本模块是否有正在运行的安装任务，无副作用。"""
        return bool(self._active)

    @staticmethod
    def installed_packages(dependencies):
        """从检测清单算出已装的具名工具包；只读计算，供确认框列单。"""
        names = []
        for item in dependencies or ():
            if getattr(item.state, "value", "") != "ready":
                continue
            if item.key == "sftp":
                packages = ("openssh-sftp-server",)
            else:
                packages = OpenWrtDependencyManager.FEATURE_PACKAGES.get(item.key, ())
            for package in packages:
                if package not in names:
                    names.append(str(package))
        return names

    def install_async(self, enabled_features):
        """主线程确认后启动后台安装；返回是否占用任务槽。"""
        if self.owner._shutting_down or self.owner.task_controller.busy:
            return False
        backend = self.owner.openwrt_backend
        if backend.snapshot.connection_state.value != "connected":
            return False
        session_id = uuid4().hex
        cancel_event = self.owner.task_controller.begin(
            CaptureTaskType.DEPENDENCY_INSTALL.value, session_id)
        if cancel_event is None:
            return False
        self._active = True
        features = dict(enabled_features or {})
        device = backend.snapshot.device
        sftp_available = bool(device.sftp_available)
        cache_dir = default_cache_dir()
        backend.snapshot = replace(
            backend.snapshot,
            progress=CaptureProgress(
                "正在安装路由器依赖", 0, 0, "按缺失清单逐包安装，耗时较长。", True),
        )
        self.owner.openwrtSnapshotChanged.emit(backend.snapshot)
        self.owner._start_openwrt_worker(
            session_id,
            lambda cancel, message: self.manager.install_all(
                features, sftp_available, device, cache_dir, cancel, message),
            cancel_event,
            self._install_succeeded,
            self._install_failed,
            None,
            self._emit_settings_message,
        )
        return True

    def _emit_settings_message(self, text, level):
        """worker 消息通道直转设置信息窗；只透传脱敏文本。"""
        self.owner.settingsMessageGenerated.emit(str(text), str(level))

    @Slot(object)
    def _install_succeeded(self, checked):
        """安装后复测清单回写快照；标签即时变已安装。"""
        backend = self.owner.openwrt_backend
        backend.snapshot = replace(backend.snapshot, dependencies=tuple(checked or ()))
        self.owner.openwrtSnapshotChanged.emit(backend.snapshot)
        self.owner.settingsMessageGenerated.emit("路由器依赖安装完成，清单已更新。", "success")
        self.owner.task_controller.finish()
        self._active = False

    @Slot(str, str)
    def _install_failed(self, summary, detail):
        """失败保留旧标签；取消走 info，其他走 error。"""
        level = "info" if "已取消" in str(summary) else "error"
        self.owner.settingsMessageGenerated.emit(f"路由器依赖安装未完成：{summary}", level)
        self.owner.task_controller.finish(failed=level == "error")
        self._active = False

    @Slot(object)
    def _uninstall_succeeded(self, checked):
        """卸载后复测清单回写快照；标签即时变缺少依赖。"""
        backend = self.owner.openwrt_backend
        backend.snapshot = replace(backend.snapshot, dependencies=tuple(checked or ()))
        self.owner.openwrtSnapshotChanged.emit(backend.snapshot)
        self.owner.settingsMessageGenerated.emit("路由器依赖卸载完成，清单已更新。", "success")
        self.owner.task_controller.finish()
        self._active = False

    @Slot(str, str)
    def _uninstall_failed(self, summary, detail):
        """失败保留旧标签；取消走 info，其他走 error。"""
        level = "info" if "已取消" in str(summary) else "error"
        self.owner.settingsMessageGenerated.emit(f"路由器依赖卸载未完成：{summary}", level)
        self.owner.task_controller.finish(failed=level == "error")
        self._active = False

    def uninstall_async(self, enabled_features, packages=None):
        """主线程确认后启动后台卸载；packages 为选中列表，空表示全卸已装项。"""
        if self.owner._shutting_down or self.owner.task_controller.busy:
            return False
        backend = self.owner.openwrt_backend
        if backend.snapshot.connection_state.value != "connected":
            return False
        session_id = uuid4().hex
        cancel_event = self.owner.task_controller.begin(
            CaptureTaskType.DEPENDENCY_UNINSTALL.value, session_id)
        if cancel_event is None:
            return False
        self._active = True
        features = dict(enabled_features or {})
        sftp_available = bool(backend.snapshot.device.sftp_available)
        backend.snapshot = replace(
            backend.snapshot,
            progress=CaptureProgress(
                "正在卸载路由器依赖", 0, 0, "只卸载具名工具包，不碰依赖库。", True),
        )
        self.owner.openwrtSnapshotChanged.emit(backend.snapshot)
        self.owner._start_openwrt_worker(
            session_id,
            lambda cancel, message: self.manager.uninstall_packages(
                features, sftp_available, cancel, message, packages),
            cancel_event,
            self._uninstall_succeeded,
            self._uninstall_failed,
            None,
            self._emit_settings_message,
        )
        return True
