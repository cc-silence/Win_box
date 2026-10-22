"""信号页面的真实动作协调；界面不直接执行远程命令。"""
from dataclasses import replace
from PySide6.QtCore import QObject
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.capture_services.openwrt.wireless_setup_models import WirelessNetwork
from .signal_setup_dialogs import AccessPointSetupDialog, RelayPasswordDialog, RelaySetupDialog
from .signal_setup_editor import configure_ap, configure_relay, ap_request, relay_request


class SignalSetupActions(QObject):
    """将一次对话框操作绑定到常驻服务，结果不会误投到下一次编辑。"""
    def __init__(self, panels, service):
        super().__init__(panels.page)
        self.panels, self.service = panels, service
        self.pending = None
        self._resume_editor = None
        service.completed.connect(self._completed)
        service.snapshotChanged.connect(self._environment_changed)

    def environment(self, resume=None):
        """编辑缺少条件时给出可操作的说明，不静默丢弃点击。"""
        state = self.service.snapshot
        env = state.environment
        if env and env.ready:
            return env
        if self._resume_editor is not None:
            return None
        if env and env.missing:
            text = ("编辑前需要补齐以下无线管理组件：\n\n" + "、".join(env.missing)
                    + "\n\n保留已有无线软件和驱动；安装计划涉及替换已有软件时停止。安装成功后自动打开编辑窗口。")
            if ConfirmDialog("补齐组件后编辑", text, self.panels.page,
                             yes_text="安装并继续", no_text="取消").exec() == ConfirmDialog.Accepted:
                self._resume_editor = resume
                if not self.service.install(env.missing):
                    self._resume_editor = None
                    MessageDialog("暂时无法编辑", "安装未开始，请等待当前任务结束后重试。", self.panels.page).exec()
        else:
            reason = "；".join(env.issues) if env and env.issues else state.detail
            MessageDialog("暂时无法编辑", reason + "\n请在发射信号面板重新检测无线组件。", self.panels.page).exec()
        return None

    def _environment_changed(self, state):
        """仅在安装任务结束且环境就绪后继续本次编辑。"""
        if self._resume_editor is None or state.busy:
            return
        resume, self._resume_editor = self._resume_editor, None
        if state.environment and state.environment.ready:
            resume()

    def _confirm(self, dialog, title, message):
        return ConfirmDialog(title, message, dialog, yes_text="继续", no_text="取消").exec() == ConfirmDialog.Accepted

    def _start(self, dialog, action, start, callback):
        if self.pending:
            return
        self.pending = (action, dialog, callback)
        dialog.set_busy(True, {"verify": "正在连接验证，随后恢复原有无线……", "save": "正在保存并核实无线状态……"}[action])
        if not start():
            self.pending = None
            dialog.set_busy(False, "任务没有开始：请等待其他任务结束，并检查连接。")

    def access_point(self, radio, band, row=None):
        env = self.environment(lambda: self.access_point(radio, band, row))
        if env is None:
            return
        dialog = AccessPointSetupDialog(radio, band, self.panels.page, row=row)
        configure_ap(dialog, env)
        dialog.cancelRequested.connect(self.service.cancel)
        def save():
            try:
                request = replace(ap_request(dialog), revision=env.data["revision"])
            except ValueError as exc:
                dialog.message(str(exc))
                return
            self._save(dialog, request)
        dialog.saveRequested.connect(save)
        self.panels._show(dialog)

    def join(self, network):
        dialog = RelayPasswordDialog(network.ssid, self.panels.page)
        dialog.save_button.setEnabled(True)
        if network.encryption == "none":
            dialog.password.setEnabled(False)
        dialog.cancelRequested.connect(self.service.cancel)
        def verify():
            password = dialog.password.edit.text() if network.encryption != "none" else ""
            if not self._confirm(dialog, "验证上级 Wi-Fi",
                "验证会让 " + network.radio + " 临时连接所选网络，可能短暂中断这块网卡原有的连接和发射信号。\n\n"
                "验证后恢复原信道与原有无线，再进入详细设置。正式保存后，同网卡发射信号会跟随上级信道。只检查 Wi-Fi 连接，不检查能否上网。"
                "建议通过网线或另一块网卡管理路由器；管理连接中断时由设备自动回滚，请等待 90 秒再重连。"):
                return
            self._start(dialog, "verify", lambda: self.service.verify(network, password),
                lambda value: self._verified(dialog, network, password, value))
        dialog.saveRequested.connect(verify)
        self.panels._show(dialog)

    def _verified(self, password_dialog, network, password, result):
        if not result.get("token"):
            password_dialog.message("验证未返回确认凭据，请重新验证。")
            return
        password_dialog.accept()
        self.relay(result.get("network", network), password=password, token=result["token"], verified=True)

    def relay(self, network, *, row=None, password="", token="", verified=False):
        env = self.environment(lambda: self.relay(network, row=row, password=password, token=token, verified=verified))
        if env is None:
            return
        dialog = RelaySetupDialog(network.ssid, self.panels.page, radio_name=network.radio, password=password, row=row)
        configure_relay(dialog, env)
        if verified:
            dialog.connection_label.setText("无线连接已验证，原有网络已恢复。")
        if row:
            old = dialog._old
            dialog.lock_bssid.setCurrentIndex(0 if old.get("bssid") else 1)
            dialog.connection_label.setText("当前状态：" + {"active": "运行中", "inactive": "未运行"}.get(row.running, "尚未确认"))
        dialog.cancelRequested.connect(self.service.cancel)
        context = {"token": token}
        def save():
            try:
                request = replace(relay_request(dialog, network, context["token"]), revision=env.data["revision"])
            except ValueError as exc:
                dialog.message(str(exc))
                return
            needs_verification = self.service.needs_verification(request)
            if needs_verification:
                if not network.bssid:
                    dialog.message("更改密码需要重新扫描并加入，才能验证明确的上级接入点。")
                    return
                if not self._confirm(dialog, "重新验证连接", "密码或验证状态已经变化，需要重新连接验证，并恢复原有无线。所选网卡的现有信号会短暂中断，可能影响管理连接。"):
                    return
                def reverified(value):
                    context["token"] = value["token"]
                    dialog.connection_label.setText("无线连接已重新验证，原有网络已恢复。")
                    dialog.message("验证成功，请确认详细设置后点击保存。")
                self._start(dialog, "verify", lambda: self.service.verify(network, request.password), reverified)
                return
            self._save(dialog, request)
        dialog.saveRequested.connect(save)
        self.panels._show(dialog)

    def edit(self, row):
        if row.mode == "ap":
            self.access_point(row.radio, self.panels.page._band_text(row).split(" · ")[0], row)
            return
        env = self.environment(lambda: self.edit(row))
        if env is None:
            return
        old = next((r for r in env.data["rows"] if r["section"] == row.section), {})
        radio = next((r for r in env.data["radios"] if r["name"] == row.radio), {})
        channel = int(radio["channel"]) if str(radio.get("channel", "")).isdigit() else None
        network = WirelessNetwork(row.radio, old.get("bssid", ""), row.ssid, channel, row.band, None, old.get("encryption", "psk2"))
        self.relay(network, row=row)

    def _save(self, dialog, request):
        if not self._confirm(dialog, "保存并启用", "设置将应用到路由器，所选网卡的无线可能短暂中断。请关闭其他正在修改路由器配置的工具。\n\n系统会先保留回滚保护，确认无线运行后再保存；失败时尝试恢复。"):
            return
        def saved(_value):
            dialog.accept()
            self.panels.empty_hint.setText("设置已保存并确认无线运行，正在重新读取信号列表。")
        self._start(dialog, "save", lambda: self.service.save(request), saved)

    def _completed(self, result):
        if self.pending is None or result.action != self.pending[0]:
            return
        _action, dialog, callback = self.pending
        self.pending = None
        closing = dialog._close_pending
        dialog.set_busy(False, result.error)
        if not result.error and not closing:
            callback(result.value)

    def dispose(self):
        """释放页面回调；已开始的恢复由常驻服务完成。"""
        if self.pending:
            self.service.cancel()
        self.pending = None
        self._resume_editor = None
        self.service.completed.disconnect(self._completed)
        self.service.snapshotChanged.disconnect(self._environment_changed)
