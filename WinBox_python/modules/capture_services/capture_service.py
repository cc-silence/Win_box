"""抓包会话常驻服务。"""

from threading import Event, Lock, Thread

from PySide6.QtCore import QObject, QThread, Signal

from modules.capture_services.backends import OpenWrtCaptureBackend, WindowsWifiCaptureBackend
from modules.capture_services.models import CaptureSessionState, WindowsCaptureCapabilities
from modules.capture_services.task_controller import CaptureTaskController
from modules.capture_services.task_worker import CaptureTaskWorker
from modules.capture_services.openwrt.models import (
    AccessPointCaptureState,
    CaptureArtifact,
    CaptureProgress,
    CaptureTaskType,
    OpenWrtConnectionState,
)
from dataclasses import replace
from uuid import uuid4


class CaptureService(QObject):
    """长期持有抓包后端和会话状态，允许主窗口销毁后任务仍有明确所有者。

    输入参数：parent 通常是 ResidentRuntime；无运行时时可由 MainWindow 临时持有。
    信号：capabilitiesChanged 返回 Windows 能力快照；stateChanged 返回稳定状态字符串；
    messageGenerated 返回用户可见文本及层级（抓包任务侧，进常规页信息窗）；
    settingsMessageGenerated 返回设置侧文本及层级（登录/登出/指纹，进设置页信息窗）；
    activityChanged 通知运行时重算待机释放。
    副作用：能力检测会在守护线程读取 Windows 驱动和安装路径，不修改系统。
    """

    capabilitiesChanged = Signal(object)
    stateChanged = Signal(str)
    messageGenerated = Signal(str, str)
    settingsMessageGenerated = Signal(str, str)
    activityChanged = Signal()
    openwrtSnapshotChanged = Signal(object)
    openwrtFingerprintRequired = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.windows_backend = WindowsWifiCaptureBackend()
        self.openwrt_backend = OpenWrtCaptureBackend()
        self.task_controller = CaptureTaskController(self)
        self.task_controller.stateChanged.connect(self._on_task_state_changed)
        self.windows_capabilities = WindowsCaptureCapabilities.unchecked()
        self.state = CaptureSessionState.IDLE
        self._probe_lock = Lock()
        self._probe_cancel = Event()
        self._probe_thread = None
        self._shutting_down = False
        # SSH 密码只保存在当前进程内的服务对象中，页面空闲回收后仍可恢复；退出时清空。
        self._openwrt_password = ""
        self._openwrt_workers = {}
        self._pending_fingerprint_request = None

    @property
    def is_busy(self):
        """返回探测、启动、抓包或停止是否正在进行，无副作用。"""

        return self.state in {
            CaptureSessionState.CHECKING,
            CaptureSessionState.STARTING,
            CaptureSessionState.CAPTURING,
            CaptureSessionState.STOPPING,
        }

    def probe_windows_capabilities_async(self):
        """在后台执行 Windows 抓包能力探测。

        返回值：True 表示创建了新探测线程；已有探测或服务退出时返回 False。
        副作用：启动守护线程并通过 Qt Signal 回传结果，不阻塞主线程。
        """

        if self._shutting_down or not self._probe_lock.acquire(blocking=False):
            return False
        self._probe_cancel.clear()
        self._set_state(CaptureSessionState.CHECKING)

        def run_probe():
            try:
                result = self.windows_backend.probe(cancel_event=self._probe_cancel)
                if not self._shutting_down:
                    self.windows_capabilities = result
                    self.capabilitiesChanged.emit(result)
                    level = "success" if result.ready else "warning"
                    text = "Windows 本机抓包环境可用。" if result.ready else "Windows 本机抓包环境未满足全部条件。"
                    self.messageGenerated.emit(text, level)
            except Exception as exc:
                if not self._shutting_down:
                    self.messageGenerated.emit(f"检测 Windows 抓包环境失败：{exc}", "error")
            finally:
                self._probe_lock.release()
                self._probe_thread = None
                if not self._shutting_down:
                    self._set_state(CaptureSessionState.IDLE)

        self._probe_thread = Thread(target=run_probe, daemon=True, name="WinBoxCaptureProbe")
        self._probe_thread.start()
        return True

    def validate_openwrt_settings(self, settings):
        """委托 OpenWrt 后端校验连接设置，不联网、不保存配置。"""

        return self.openwrt_backend.validate_settings(settings)

    @property
    def openwrt_snapshot(self):
        """返回页面可回放的 OpenWrt 快照，不暴露后端协作者。"""

        return self.openwrt_backend.snapshot

    def set_openwrt_access_points(self, access_points):
        """替换 AP 模型并通知所有已创建页面；不执行扫描。"""

        snapshot = self.openwrt_backend.set_access_points(access_points)
        self.openwrtSnapshotChanged.emit(snapshot)

    def set_openwrt_selected_bssids(self, bssids):
        """更新共享目标集合并广播快照；后端任务只读取该稳定选择。"""

        snapshot = self.openwrt_backend.set_selected_bssids(bssids)
        self.openwrtSnapshotChanged.emit(snapshot)

    def _on_task_state_changed(self, state, task_type, session_id):
        """把通用任务控制器状态同步到服务和 OpenWrt 页面快照。"""

        self._set_state(CaptureSessionState(state))
        try:
            normalized_type = (
                CaptureTaskType.NONE
                if state in {"idle", "failed"}
                else CaptureTaskType(task_type)
            )
        except ValueError:
            normalized_type = CaptureTaskType.NONE
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            task_type=normalized_type,
            task_state=state,
            session_id=session_id,
            progress=CaptureProgress() if state in {"idle", "failed"} else self.openwrt_backend.snapshot.progress,
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)

    def connect_openwrt_async(self, settings, expected_fingerprint=""):
        """在服务持有的 QThread 中连接 OpenWrt 并执行只读探测。

        返回值：成功启动返回 True；已有任务或服务退出时返回 False。密码从服务内存读取，
        不进入 settings、signal 或日志。副作用：可能建立 SSH/SFTP 连接。
        """

        if self._shutting_down or self.task_controller.busy:
            return False
        session_id = uuid4().hex
        cancel_event = self.task_controller.begin(
            CaptureTaskType.CONNECT.value,
            session_id,
            CaptureSessionState.STARTING,
        )
        if cancel_event is None:
            return False
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            connection_state=OpenWrtConnectionState.CONNECTING,
            connection_detail="正在连接 OpenWrt...",
            last_error="",
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        settings_copy = dict(settings)
        password = self._openwrt_password

        def operation(event):
            return self.openwrt_backend.connect(
                settings_copy,
                password,
                expected_fingerprint=expected_fingerprint,
                cancel_event=event,
            )

        self._start_openwrt_worker(
            session_id,
            operation,
            cancel_event,
            self._on_openwrt_connect_succeeded,
        )
        return True

    def disconnect_openwrt_async(self):
        """在后台关闭 OpenWrt SSH/SFTP，避免主线程同步清理网络资源。"""

        if self._shutting_down or self.task_controller.busy:
            return False
        session_id = uuid4().hex
        cancel_event = self.task_controller.begin(
            CaptureTaskType.CONNECT.value,
            session_id,
            CaptureSessionState.STOPPING,
        )
        if cancel_event is None:
            return False
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            connection_state=OpenWrtConnectionState.DISCONNECTING,
            connection_detail="正在断开 OpenWrt...",
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        self._start_openwrt_worker(
            session_id,
            lambda _event: self.openwrt_backend.disconnect(),
            cancel_event,
            self._on_openwrt_disconnect_succeeded,
        )
        return True

    def scan_openwrt_wifi_async(self, settings):
        """在后台执行已获主线程确认的 OpenWrt Wi-Fi 扫描。

        返回 True 表示 worker 已启动。副作用：短时修改无线运行态；后端保证清理临时
        monitor、PID 和工作目录，页面不能直接调用后端。
        """

        if self._shutting_down or self.task_controller.busy:
            return False
        if self.openwrt_backend.snapshot.connection_state != OpenWrtConnectionState.CONNECTED:
            return False
        session_id = uuid4().hex
        cancel_event = self.task_controller.begin(
            CaptureTaskType.WIFI_SCAN.value, session_id, CaptureSessionState.STARTING
        )
        if cancel_event is None:
            return False
        options = dict(settings)
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            progress=CaptureProgress("正在扫描 Wi-Fi", 0, 0, "正在创建临时 monitor 接口。", True),
            last_error="",
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        self._start_openwrt_worker(
            session_id,
            lambda event, progress: self.openwrt_backend.scan_wifi(
                session_id,
                options,
                event,
                progress,
            ),
            cancel_event,
            self._on_openwrt_scan_succeeded,
            self._on_openwrt_scan_failed,
            self._on_openwrt_scan_progress,
        )
        return True

    def capture_openwrt_pmkid_async(self, settings, selected_bssids=()):
        """在后台执行主线程已授权的被动 PMKID 原始包采集。

        返回 True 表示任务已启动。手动过滤模式必须传入已选择 BSSID；本方法不创建
        弹窗。后端只保留原始 PCAPNG，不在此阶段声明已获得有效 PMKID。
        """

        if self._shutting_down or self.task_controller.busy:
            return False
        if self.openwrt_backend.snapshot.connection_state != OpenWrtConnectionState.CONNECTED:
            return False
        mode = "global" if settings.get("mode") == "global" else "filter"
        targets = tuple(selected_bssids) if mode == "filter" else ()
        if mode == "filter" and not targets:
            return False
        task_type = (
            CaptureTaskType.PMKID_GLOBAL
            if mode == "global"
            else CaptureTaskType.PMKID_FILTER
        )
        session_id = uuid4().hex
        cancel_event = self.task_controller.begin(
            task_type.value,
            session_id,
            CaptureSessionState.STARTING,
        )
        if cancel_event is None:
            return False
        options = dict(settings)
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            progress=CaptureProgress(
                "正在采集 PMKID",
                0,
                0,
                "正在创建临时 monitor 接口。",
                True,
            ),
            last_error="",
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        self._start_openwrt_worker(
            session_id,
            lambda event, progress: self.openwrt_backend.capture_pmkid(
                session_id,
                options,
                targets,
                event,
                progress,
            ),
            cancel_event,
            self._on_openwrt_pmkid_succeeded,
            self._on_openwrt_pmkid_failed,
            self._on_openwrt_pmkid_progress,
        )
        return True

    def capture_openwrt_handshake_async(self, settings, selected_bssids=()):
        """在后台执行主线程已授权的单目标被动 H 任务。

        返回 True 表示任务已启动。目标必须来自最近一次 S 快照且恰好选择一个；本方法不
        创建弹窗，也不接受或执行 D 操作。产物只标记为未验证的原始 CAP。
        """

        if self._shutting_down or self.task_controller.busy:
            return False
        if self.openwrt_backend.snapshot.connection_state != OpenWrtConnectionState.CONNECTED:
            return False
        selected = {str(value).upper() for value in selected_bssids}
        targets = tuple(
            point
            for point in self.openwrt_backend.snapshot.access_points
            if point.bssid.upper() in selected
        )
        if len(targets) != 1:
            return False
        target = targets[0]
        if not target.channel:
            return False
        session_id = uuid4().hex
        cancel_event = self.task_controller.begin(
            CaptureTaskType.HANDSHAKE.value,
            session_id,
            CaptureSessionState.STARTING,
        )
        if cancel_event is None:
            return False
        options = dict(settings)
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            access_points=self._set_capture_state(
                self.openwrt_backend.snapshot.access_points,
                target.bssid,
                AccessPointCaptureState.PARTIAL,
            ),
            progress=CaptureProgress(
                "正在被动等待握手",
                0,
                0,
                "正在创建目标信道的临时 monitor 接口。",
                True,
            ),
            last_error="",
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        self._start_openwrt_worker(
            session_id,
            lambda event, progress: self.openwrt_backend.capture_handshake_passive(
                session_id,
                options,
                target,
                event,
                progress,
            ),
            cancel_event,
            self._on_openwrt_handshake_succeeded,
            lambda summary, detail, bssid=target.bssid: self._on_openwrt_handshake_failed(
                summary,
                detail,
                bssid,
            ),
            self._on_openwrt_handshake_progress,
        )
        return True

    def cancel_openwrt_task(self):
        """请求当前 OpenWrt worker 正常清理并停止，不强制终止 QThread。

        返回 True 表示已发出取消请求。副作用：任务状态进入 STOPPING；worker 会在 finally
        中停止登记 PID、删除临时 monitor 和远端工作目录。
        """

        return self.task_controller.cancel()

    def reject_openwrt_fingerprint(self):
        """用户拒绝首次指纹时恢复未连接快照，不启动网络操作。"""

        self._pending_fingerprint_request = None
        self._openwrt_password = ""
        snapshot = self.openwrt_backend.disconnect()
        self.openwrtSnapshotChanged.emit(snapshot)
        self.settingsMessageGenerated.emit("已取消连接，未信任 OpenWrt 主机指纹。", "warning")

    def _start_openwrt_worker(
        self,
        session_id,
        operation,
        cancel_event,
        success_slot,
        failure_slot=None,
        progress_slot=None,
    ):
        """创建服务所有的 QThread/worker，并集中连接完成与清理信号。"""

        thread = QThread(self)
        worker = CaptureTaskWorker(
            operation,
            cancel_event,
            progress_enabled=progress_slot is not None,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(success_slot)
        worker.failed.connect(failure_slot or self._on_openwrt_worker_failed)
        if progress_slot is not None:
            worker.progressChanged.connect(progress_slot)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(lambda key=session_id: self._cleanup_openwrt_worker(key))
        thread.finished.connect(thread.deleteLater)
        self._openwrt_workers[session_id] = (thread, worker)
        thread.start()

    def _on_openwrt_connect_succeeded(self, result):
        """在主线程处理连接结果；两种指纹确认都不视为失败。"""

        if result.status in {"fingerprint_required", "fingerprint_changed"}:
            self._pending_fingerprint_request = result
            self.openwrt_backend.snapshot = replace(
                self.openwrt_backend.snapshot,
                connection_state=(
                    OpenWrtConnectionState.FINGERPRINT_CHANGED
                    if result.status == "fingerprint_changed"
                    else OpenWrtConnectionState.FINGERPRINT_REQUIRED
                ),
                connection_detail=result.detail,
                host_fingerprint=result.fingerprint,
            )
            self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
            # 先释放当前连接任务，再让页面弹窗。Qt 同线程信号默认直接调用槽函数；
            # 如果反过来，用户确认后立即重连会被仍占用的任务互斥器拒绝。
            self.task_controller.finish()
            self.openwrtFingerprintRequired.emit(result)
            return
        self._pending_fingerprint_request = None
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            connection_state=OpenWrtConnectionState.CONNECTED,
            connection_detail=result.detail,
            host_fingerprint=result.fingerprint,
            device=result.device,
            dependencies=result.dependencies,
            last_error="",
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        self.settingsMessageGenerated.emit("OpenWrt 路由器登录成功，设备和依赖检测已完成。", "success")
        self.task_controller.finish()

    def _on_openwrt_disconnect_succeeded(self, snapshot):
        """在主线程回放断开后的初始状态。"""

        self._pending_fingerprint_request = None
        self._openwrt_password = ""
        self.openwrtSnapshotChanged.emit(snapshot)
        self.settingsMessageGenerated.emit("已断开 OpenWrt 路由器。", "info")
        self.task_controller.finish()

    def _on_openwrt_scan_succeeded(self, result):
        """将后台解析出的 AP 快照发布给所有页面。

        扫描 CSV 只是会话临时目录中的中间文件（成功后会被清理），表格才是扫描产物，
        因此不再将其记为持久产物，避免产物路径指向已清理的临时文件。
        """

        existing_selection = {item.bssid for item in self.openwrt_backend.snapshot.access_points if item.selected}
        access_points = tuple(
            point.with_selected(point.bssid in existing_selection) for point in result.access_points
        )
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            access_points=access_points,
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        if access_points:
            self.messageGenerated.emit(
                f"Wi-Fi 扫描完成，发现 {len(access_points)} 个信号。",
                "success",
            )
        else:
            self.messageGenerated.emit(
                "Wi-Fi 扫描完成，但没有发现信号。建议增加扫描时间、确认频段，或检查路由器无线网卡状态。",
                "warning",
            )
        self.task_controller.finish()

    def _on_openwrt_scan_progress(self, update):
        """在 Qt 主线程发布倒计时和增量 AP 结果，不让 worker 直接修改页面。"""

        snapshot = self.openwrt_backend.snapshot
        if snapshot.task_type != CaptureTaskType.WIFI_SCAN:
            return
        if snapshot.task_state == CaptureSessionState.STARTING.value:
            self.task_controller.set_state(CaptureSessionState.CAPTURING)
            snapshot = self.openwrt_backend.snapshot
        existing_selection = {point.bssid for point in snapshot.access_points if point.selected}
        access_points = snapshot.access_points
        if update.access_points:
            access_points = tuple(
                point.with_selected(point.bssid in existing_selection)
                for point in update.access_points
            )
        remaining = max(0, int(update.total) - int(update.elapsed))
        self.openwrt_backend.snapshot = replace(
            snapshot,
            access_points=access_points,
            progress=CaptureProgress(
                "正在扫描 Wi-Fi",
                int(update.elapsed),
                int(update.total),
                f"剩余约 {remaining} 秒，已发现 {len(access_points)} 个信号。",
                False,
            ),
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)

    def _on_openwrt_scan_failed(self, summary, detail):
        """扫描失败不关闭已验证的 SSH 会话，保留失败原因便于用户重试。"""

        self.openwrt_backend.snapshot = self._task_failure_snapshot(summary)
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        level = "info" if "已取消" in str(summary) else "error"
        self.messageGenerated.emit(f"Wi-Fi 扫描未完成：{summary}", level)
        self.task_controller.finish(failed=level == "error")

    def _on_openwrt_pmkid_progress(self, update):
        """在 Qt 主线程发布 PMKID 有限时长进度。"""

        snapshot = self.openwrt_backend.snapshot
        if snapshot.task_type not in {
            CaptureTaskType.PMKID_GLOBAL,
            CaptureTaskType.PMKID_FILTER,
        }:
            return
        if snapshot.task_state == CaptureSessionState.STARTING.value:
            self.task_controller.set_state(CaptureSessionState.CAPTURING)
            snapshot = self.openwrt_backend.snapshot
        remaining = max(0, int(update.total) - int(update.elapsed))
        self.openwrt_backend.snapshot = replace(
            snapshot,
            progress=CaptureProgress(
                "正在采集 PMKID",
                int(update.elapsed),
                int(update.total),
                f"剩余约 {remaining} 秒；当前仅保存原始 PCAPNG，完成后再验证内容。",
                False,
            ),
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)

    def _on_openwrt_pmkid_succeeded(self, result):
        """保存 PMKID 原始产物快照，不把未转换文件误标为已验证。"""

        artifact = CaptureArtifact("pmkid_pcapng", result.pcapng_path, verified=False)
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            artifacts=self.openwrt_backend.snapshot.artifacts + (artifact,),
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        self.messageGenerated.emit(
            f"PMKID 任务完成，原始 PCAPNG 已保留：{result.pcapng_path}。文件内容尚未转换验证。",
            "success",
        )
        self.task_controller.finish()

    def _on_openwrt_pmkid_failed(self, summary, detail):
        """PMKID 失败保留 SSH 会话，并显示可重试的结构化原因。"""

        self.openwrt_backend.snapshot = self._task_failure_snapshot(summary)
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        level = "info" if "已取消" in str(summary) else "error"
        self.messageGenerated.emit(f"PMKID 任务未完成：{summary}", level)
        self.task_controller.finish(failed=level == "error")

    def _on_openwrt_handshake_progress(self, update):
        """在 Qt 主线程发布 H 模块有限时长进度。"""

        snapshot = self.openwrt_backend.snapshot
        if snapshot.task_type != CaptureTaskType.HANDSHAKE:
            return
        if snapshot.task_state == CaptureSessionState.STARTING.value:
            self.task_controller.set_state(CaptureSessionState.CAPTURING)
            snapshot = self.openwrt_backend.snapshot
        remaining = max(0, int(update.total) - int(update.elapsed))
        self.openwrt_backend.snapshot = replace(
            snapshot,
            progress=CaptureProgress(
                "正在被动等待握手",
                int(update.elapsed),
                int(update.total),
                f"剩余约 {remaining} 秒；当前未执行主动断连，完成后仅保留原始 CAP。",
                False,
            ),
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)

    def _on_openwrt_handshake_succeeded(self, result):
        """保存 H 原始产物并按 EAPOL 初筛结论诚实报告，不虚构有效握手。"""

        artifact = CaptureArtifact(
            "handshake_cap",
            result.cap_path,
            bssid=result.bssid,
            ssid=result.ssid,
            verified=False,
        )
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            access_points=self._set_capture_state(
                self.openwrt_backend.snapshot.access_points,
                result.bssid,
                AccessPointCaptureState.PARTIAL,
            ),
            artifacts=self.openwrt_backend.snapshot.artifacts + (artifact,),
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        if result.has_eapol is True:
            self.messageGenerated.emit(
                f"定向采集结束：包中发现 EAPOL 帧，待转换确认是否为完整握手：{result.cap_path}。",
                "success",
            )
        elif result.has_eapol is False:
            self.messageGenerated.emit(
                f"定向采集结束：包中未发现 EAPOL，本次可能没有抓到握手，"
                f"原始包已保留可复查：{result.cap_path}。",
                "warning",
            )
        else:
            self.messageGenerated.emit(
                f"定向采集结束：原始包已保留：{result.cap_path}。文件格式无法解析，内容尚未验证。",
                "warning",
            )
        self.task_controller.finish()

    def _on_openwrt_handshake_failed(self, summary, detail, target_bssid):
        """H 任务失败时保留连接和目标选择，并显示可重试原因。"""

        snapshot = self._task_failure_snapshot(summary)
        level = "info" if "已取消" in str(summary) else "error"
        snapshot = replace(
            snapshot,
            access_points=self._set_capture_state(
                snapshot.access_points,
                target_bssid,
                AccessPointCaptureState.PENDING
                if level == "info"
                else AccessPointCaptureState.FAILED,
            ),
        )
        self.openwrt_backend.snapshot = snapshot
        self.openwrtSnapshotChanged.emit(snapshot)
        self.messageGenerated.emit(f"定向任务未完成：{summary}", level)
        self.task_controller.finish(failed=level == "error")

    @staticmethod
    def _set_capture_state(access_points, bssid, state):
        """返回更新单个目标状态的新 AP 元组，不修改共享不可变模型。"""

        normalized = str(bssid).upper()
        return tuple(
            replace(point, capture_state=state)
            if point.bssid.upper() == normalized
            else point
            for point in access_points
        )

    def _task_failure_snapshot(self, summary):
        """生成任务失败快照；底层连接失效时同步撤销页面的已连接状态。

        参数：summary 是 worker 返回的用户摘要。返回更新后的不可变快照，不发信号。
        副作用：无远程操作；只读取底层 transport 活动状态，防止文件传输超时关闭连接后
        页面仍开放后续动作。
        """

        changes = {"last_error": str(summary)}
        if not self.openwrt_backend.ssh_client.connected:
            changes.update(
                connection_state=OpenWrtConnectionState.DISCONNECTED,
                connection_detail="与 OpenWrt 的连接已断开，请重新登录后再试。",
            )
        return replace(self.openwrt_backend.snapshot, **changes)

    def _on_openwrt_worker_failed(self, summary, detail):
        """把连接/探测异常转换为 FAILED 快照和用户可读提示。"""

        self.openwrt_backend.disconnect()
        self._openwrt_password = ""
        self.openwrt_backend.snapshot = replace(
            self.openwrt_backend.snapshot,
            connection_state=OpenWrtConnectionState.FAILED,
            connection_detail="OpenWrt 登录或设备探测失败。",
            last_error=str(summary),
        )
        self.openwrtSnapshotChanged.emit(self.openwrt_backend.snapshot)
        self.settingsMessageGenerated.emit(
            f"OpenWrt 登录失败：{summary}\n建议检查地址、端口、认证信息和路由器 SSH 服务。",
            "error",
        )
        self.task_controller.finish(failed=True)

    def _cleanup_openwrt_worker(self, session_id):
        """线程结束后释放服务强引用，页面生命周期不参与该过程。"""

        self._openwrt_workers.pop(str(session_id), None)

    def set_openwrt_password(self, password):
        """仅在当前进程内保存 SSH 密码；不写配置、不记录日志、不发送信号。"""

        self._openwrt_password = str(password or "")

    def openwrt_password(self):
        """返回当前进程内的 SSH 密码，供后续 OpenWrt 后端连接时读取。"""

        return self._openwrt_password

    @staticmethod
    def _openwrt_credential_target(settings):
        """按地址、端口和用户名生成 Windows 凭据键，不包含密码。"""

        host = str(settings.get("host", "")).strip().casefold()
        port = int(settings.get("port", 22))
        user = str(settings.get("user", "root")).strip().casefold()
        return f"WinBox:OpenWrt:{host}:{port}:{user}"

    def load_saved_openwrt_password(self, settings):
        """读取当前路由器保存的密码并同步到进程内存；未启用时返回空。"""

        if not bool(settings.get("remember_password", False)):
            return ""
        from modules.platform_services.windows_credentials import read_generic_password

        password = read_generic_password(self._openwrt_credential_target(settings))
        self._openwrt_password = password
        return password

    def save_openwrt_password_preference(self, settings):
        """按“记住密码”状态写入或删除 Windows 凭据，不把密码写入 JSON。"""

        from modules.platform_services.windows_credentials import (
            delete_generic_password,
            write_generic_password,
        )

        target = self._openwrt_credential_target(settings)
        if bool(settings.get("remember_password", False)) and self._openwrt_password:
            write_generic_password(target, settings.get("user", "root"), self._openwrt_password)
        else:
            delete_generic_password(target)

    def forget_saved_openwrt_password(self, settings):
        """删除当前地址对应的凭据，并清空进程内存密码。"""

        from modules.platform_services.windows_credentials import delete_generic_password

        delete_generic_password(self._openwrt_credential_target(settings))
        self._openwrt_password = ""

    def _set_state(self, state):
        """更新会话状态并通知页面和常驻运行时重新评估活动。"""

        if self.state == state:
            return
        self.state = state
        self.stateChanged.emit(state.value)
        self.activityChanged.emit()

    def shutdown(self):
        """应用退出时停止所有后端并阻止新的后台探测。

        返回值：无。副作用：请求本机与 OpenWrt 后端停止；后端 stop 必须幂等。
        """

        self._shutting_down = True
        self._probe_cancel.set()
        self.task_controller.cancel()
        self.windows_backend.stop()
        self.openwrt_backend.stop()
        # SSH close 会中断正在握手、探测或打开 SFTP 的 worker；随后限时等待服务持有的
        # QThread 退出，避免 QApplication 销毁时出现 QThread still running。
        for thread, _worker in tuple(self._openwrt_workers.values()):
            thread.quit()
            # SSH connect 最长 15 秒；close 通常会立即中断，但 DNS/系统调用不一定响应。
            # 退出阶段最多等待 20 秒，优先保证 QObject 销毁前线程真正结束。
            thread.wait(20000)
        self._openwrt_workers.clear()
        probe_thread = self._probe_thread
        if probe_thread is not None and probe_thread.is_alive():
            # 平台探测会观察取消事件并终止 netsh；短暂等待避免 QObject 父链先于线程销毁。
            probe_thread.join(timeout=2)
        self._probe_thread = None
        self._openwrt_password = ""
        self.state = CaptureSessionState.IDLE
        self.activityChanged.emit()
