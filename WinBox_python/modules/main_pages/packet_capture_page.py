"""WinBox 抓包主页面。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QTabWidget, QHBoxLayout

from modules.config_manager import ConfigManager
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.main_pages.info_panel import InfoPanel
from modules.main_pages.packet_capture.capture_page_styles import CapturePageStyleManager
from modules.main_pages.packet_capture.openwrt.openwrt_page import OpenWrtPage
from modules.main_pages.packet_capture.windows_capture_tab import WindowsCaptureTab
from modules.main_pages.packet_capture.vertical_tab_bar import VerticalTextTabBar
from modules.common_widgets.common_dialogs import MessageDialog
from modules.main_pages.packet_capture.openwrt.confirmation_helpers import confirm_host_fingerprint
from modules.common_widgets.common_dialogs import ConfirmDialog


class PacketCapturePage(QFrame):
    """主窗口堆栈中的抓包页面，协调两个后端标签和共享信息面板。

    参数：capture_service 由 ResidentRuntime 长期持有；scale_manager 跟随主窗口缩放；
    settings_manager 可由测试注入。页面只装配 UI 和保存普通配置，不执行平台命令。
    副作用：构造时读取抓包配置并连接服务信号；页面销毁不会停止后台抓包服务。
    """

    TAB_KEYS = ("windows", "openwrt")

    def __init__(self, capture_service, parent=None, scale_manager=None, settings_manager=None):
        super().__init__(parent)
        self.setObjectName("packetCapturePage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.capture_service = capture_service
        self.scale_manager = scale_manager
        self.settings_manager = settings_manager or CaptureSettingsManager()
        self.settings = self.settings_manager.load()
        self.light_theme = False
        self.style_mgr = CapturePageStyleManager(self)

        self.root_layout = QHBoxLayout(self)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.root_layout.setSpacing(6)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("captureModeTabs")
        self.tabs.setTabPosition(QTabWidget.West)
        self.tabs.setTabBar(VerticalTextTabBar(self.tabs))
        self.tabs.setDocumentMode(True)
        self.tabs.setContentsMargins(0, 0, 0, 0)

        saved_font_delta = int(ConfigManager().load().get("ui", "info_font_delta", fallback="0"))
        self.info_panel = self._create_info_panel(
            saved_font_delta,
            "抓包环境、设备探测和任务信息会显示在这里。",
            "抓包功能架构已建立。\n\n"
            "Windows 本机模式会先检查 Npcap、Wireshark 工具和网卡监控模式。\n"
            "OpenWrt 模式将通过 SSH 控制已授权设备，抓包结果保存为 PCAPNG，并生成 22000。\n"
            "主动断连默认关闭，任何有影响的操作都会在执行前再次确认。",
        )
        self.settings_info_panel = self._create_info_panel(
            saved_font_delta,
            "路由器登录、设备检测和依赖安装信息会显示在这里。",
            "等待登录 OpenWrt 路由器。\n\n"
            "登录后会显示设备探测、SFTP 和抓包依赖检查结果。\n"
            "依赖安装失败时，详细原因和处理建议也会保留在这里。",
        )
        self.windows_tab = WindowsCaptureTab(self.capture_service, self.tabs)
        self.openwrt_tab = OpenWrtPage(
            self.capture_service,
            self.settings["openwrt"],
            self.info_panel,
            self.settings_info_panel,
            self.tabs,
        )
        self.tabs.addTab(self.windows_tab, "网卡抓包")
        self.tabs.addTab(self.openwrt_tab, "路由器抓包")
        initial_index = 1 if self.settings.get("last_tab") == "openwrt" else 0
        self.tabs.setCurrentIndex(initial_index)
        self.root_layout.addWidget(self.tabs, 1)

        self.tabs.currentChanged.connect(self._save_current_tab)
        self.openwrt_tab.settingsChanged.connect(self._save_openwrt_settings)
        self.openwrt_tab.actionRequested.connect(self._handle_openwrt_action)
        self.capture_service.openwrtFingerprintRequired.connect(
            self._confirm_openwrt_fingerprint
        )
        self.capture_service.messageGenerated.connect(self.info_panel.append_info)
        self.capture_service.messageGenerated.connect(
            self.settings_info_panel.append_info
        )
        self.style_mgr.set_light_theme(False)
        self.style_mgr.apply_scale()

    def _create_info_panel(self, font_delta, placeholder, default_text):
        """创建抓包页统一样式的信息窗口，不连接服务信号。"""

        return InfoPanel(
            self,
            placeholder_text=placeholder,
            default_text=default_text,
            light_theme=self.light_theme,
            scale_manager=self.scale_manager,
            initial_font_delta=font_delta,
            save_font_delta_callback=self._save_info_font_delta,
            floating_zoom_controls=True,
            color_success_messages=True,
        )

    def _save_current_tab(self, index):
        """标签切换后保存最后页面；只写普通偏好，不影响正在运行的抓包服务。"""

        if 0 <= index < len(self.TAB_KEYS):
            self.settings["last_tab"] = self.TAB_KEYS[index]
            self._save_settings_with_feedback()

    def _save_openwrt_settings(self):
        """保存 OpenWrt 普通设置，明确不收集密码控件内容。"""

        self.settings["openwrt"].update(self.openwrt_tab.collect_settings())
        self._save_settings_with_feedback()

    def _handle_openwrt_action(self, action):
        """在主线程处理 OpenWrt 页面动作，确认和配置保存都在 worker 启动前完成。"""

        if action == "fingerprint_preference_changed":
            # 用户取消“保存此设备的主机指纹”时，必须同时移除当前设备的旧记录。
            # 否则连接器仍会读取旧指纹，把用户主动改为临时信任误判成主机指纹变化。
            connection = self.openwrt_tab.settings_page.connection
            if not connection.fingerprint_check.isChecked():
                settings = self.openwrt_tab.connection_settings()
                try:
                    key = self._fingerprint_key(settings.get("host", ""), settings.get("port", 22))
                    self.settings["openwrt"].setdefault("trusted_host_fingerprints", {}).pop(key, None)
                except (TypeError, ValueError):
                    # 地址或端口尚未填写完整时没有可删除的稳定键，保存普通偏好即可。
                    pass
            self._save_openwrt_settings()
            return
        if action == "scan":
            self._start_openwrt_scan()
            return
        if action == "pmkid":
            self._start_openwrt_pmkid()
            return
        if action == "stop":
            if self.capture_service.cancel_openwrt_task():
                task_type = self.capture_service.openwrt_snapshot.task_type.value
                task_name = "PMKID 任务" if task_type.startswith("pmkid_") else "Wi-Fi 扫描"
                self.info_panel.append_info(
                    f"正在停止{task_name}并清理路由器临时资源...",
                    "info",
                )
            return
        if action != "connect":
            # 其他功能尚未接后端，按钮应保持禁用；这里保留防御性反馈，避免外部误触。
            self.info_panel.append_info(f"功能尚未接入：{action}", "warning")
            return
        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value in {"connected", "disconnecting"}:
            if not self.capture_service.disconnect_openwrt_async():
                self.info_panel.append_info("当前有任务运行，暂时不能断开路由器。", "warning")
            return
        settings = self.openwrt_tab.connection_settings()
        # 登录瞬间直接读取当前可见密码框，不能只依赖 textChanged 曾经同步到服务内存。
        # 页面重建、凭据回显或 Qt 信号顺序变化时，界面已有密码仍必须能正常登录。
        password = self.openwrt_tab.settings_page.connection.password_text()
        if settings.get("auth_method") == "password":
            self.capture_service.set_openwrt_password(password)
        try:
            normalized = self.capture_service.validate_openwrt_settings(settings)
        except Exception as exc:
            MessageDialog(
                "OpenWrt 登录设置有误",
                f"无法开始登录。\n\n原因：{exc}\n\n请检查路由器地址、SSH 端口和用户名。",
                self,
            ).exec()
            return
        settings.update(normalized)
        if (
            settings.get("auth_method") == "password"
            and not password
        ):
            message = (
                "当前选择密码认证，但没有填写路由器 SSH 密码。\n\n"
                "请输入 OpenWrt 的 root 登录密码后再试；如果设备使用私钥登录，"
                "请将认证方式切换为“私钥”并选择对应文件。"
            )
            self.settings_info_panel.append_info(message, "error")
            MessageDialog("缺少路由器密码", message, self).exec()
            return
        if (
            settings.get("auth_method") == "private_key"
            and not str(settings.get("private_key_path", "")).strip()
        ):
            message = "当前选择私钥认证，但没有选择 SSH 私钥文件。请选择 OpenSSH/PEM 私钥后再试。"
            self.settings_info_panel.append_info(message, "error")
            MessageDialog("缺少 SSH 私钥", message, self).exec()
            return
        self.settings["openwrt"].update(settings)
        if not self._save_settings_with_feedback():
            return
        try:
            self.capture_service.save_openwrt_password_preference(settings)
        except OSError as exc:
            MessageDialog(
                "保存路由器密码失败",
                f"Windows 凭据管理器无法保存密码。\n\n原因：{exc}\n\n"
                "可以取消“记住密码”后继续登录，密码仍只在当前进程内使用。",
                self,
            ).exec()
            return
        fingerprint_key = self._fingerprint_key(normalized["host"], normalized["port"])
        # 未勾选时只进行本次人工核对，绝不读取历史指纹；勾选时才启用长期自动校验。
        expected = ""
        if bool(settings.get("remember_host_fingerprint", False)):
            expected = self.settings["openwrt"].get("trusted_host_fingerprints", {}).get(
                fingerprint_key,
                "",
            )
        if not self.capture_service.connect_openwrt_async(settings, expected):
            self.info_panel.append_info("当前已有抓包或连接任务，请等待完成后重试。", "warning")

    def _start_openwrt_scan(self):
        """主线程确认无线运行态变更后启动扫描 worker。"""

        settings = self.openwrt_tab.connection_settings()
        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            message = "开始 Wi-Fi 扫描前，请先在“抓包设置”中登录 OpenWrt 路由器。"
            self.info_panel.append_info(message, "warning")
            self.settings_info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            # 用户确认提示后直接进入 SSH 设置，避免还要手动寻找登录入口。
            self.openwrt_tab.tabs.setCurrentIndex(1)
            self.openwrt_tab.settings_page.connection.login_button.setFocus()
            return
        if not bool(settings.get("skip_scan_confirmation", False)):
            dialog = ConfirmDialog(
                "开始 Wi-Fi 扫描",
                "扫描会在所选频段短时创建 WinBox 专属 monitor 接口，并运行 airodump-ng。\n\n"
                "不会修改 UCI 配置、不会重载 Wi-Fi、不会主动断开任何客户端；任务结束、失败或取消时都会删除该临时接口。\n\n"
                "请确认你拥有此路由器和相关网络的管理或测试授权。",
                self,
                remember_option_text="下次不再提示",
            )
            if dialog.exec() != ConfirmDialog.Accepted:
                return
            if dialog.remember_checked:
                settings["skip_scan_confirmation"] = True
                self.settings["openwrt"]["skip_scan_confirmation"] = True
                if not self._save_settings_with_feedback():
                    return
        try:
            settings["resolved_output_dir"] = str(CaptureSettingsManager.normalized_output_dir(settings.get("output_dir")))
        except Exception as exc:
            self.info_panel.append_info(f"抓包结果目录无效：{exc}", "error")
            return
        if not self.capture_service.scan_openwrt_wifi_async(settings):
            self.info_panel.append_info("当前未连接路由器或已有任务运行，不能开始扫描。", "warning")

    def _start_openwrt_pmkid(self):
        """验证连接和目标后，在主线程确认授权并启动被动 PMKID 任务。"""

        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            message = "开始 PMKID 任务前，请先在“抓包设置”中登录 OpenWrt 路由器。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            self.openwrt_tab.tabs.setCurrentIndex(1)
            self.openwrt_tab.settings_page.connection.login_button.setFocus()
            return
        settings = self.openwrt_tab.connection_settings()
        selected = tuple(point.bssid for point in snapshot.access_points if point.selected)
        if settings.get("mode") != "global" and not selected:
            message = "当前为手动过滤模式，请先在扫描结果表中勾选至少一个目标。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请选择目标", message, self).exec()
            return
        mode_text = "所选目标" if selected else "当前频段"
        if ConfirmDialog(
            "开始 PMKID 任务",
            f"将对{mode_text}进行限定时间的被动 PMKID 数据采集。\n\n"
            "当前实现不会启用 active beacon，不会发送 deauth，不会修改 UCI；任务结束后会保留原始 PCAPNG，"
            "但在转换验证完成前不代表已经获得有效 PMKID。\n\n"
            "请确认你拥有相关设备和网络的管理或测试授权。",
            self,
            yes_text="确认并开始",
            no_text="取消",
        ).exec() != ConfirmDialog.Accepted:
            return
        try:
            settings["resolved_output_dir"] = str(
                CaptureSettingsManager.normalized_output_dir(settings.get("output_dir"))
            )
        except Exception as exc:
            self.info_panel.append_info(f"结果目录无效：{exc}", "error")
            return
        if not self.capture_service.capture_openwrt_pmkid_async(settings, selected):
            self.info_panel.append_info("当前任务条件不满足或已有任务运行，不能开始 PMKID。", "warning")

    def _confirm_openwrt_fingerprint(self, result):
        """显示首次指纹确认，确认后保存并重新发起后台连接。"""

        settings = self.openwrt_tab.connection_settings()
        host = str(settings.get("host", "")).strip()
        port = int(settings.get("port", 22))
        accepted, _dialog_remember_fingerprint = confirm_host_fingerprint(
            self,
            host,
            port,
            result.key_type,
            result.fingerprint,
        )
        if not accepted:
            self.capture_service.reject_openwrt_fingerprint()
            return
        # 设置页的复选框是唯一的长期保存开关；弹窗仅负责让用户本次核对指纹。
        if bool(settings.get("remember_host_fingerprint", False)):
            fingerprints = self.settings["openwrt"].setdefault(
                "trusted_host_fingerprints",
                {},
            )
            fingerprints[self._fingerprint_key(host, port)] = result.fingerprint
            if not self._save_settings_with_feedback():
                self.capture_service.reject_openwrt_fingerprint()
                return
        self.capture_service.connect_openwrt_async(settings, result.fingerprint)

    @staticmethod
    def _fingerprint_key(host, port):
        """生成稳定的主机指纹配置键，区分同地址不同 SSH 端口。"""

        return f"{str(host).strip().casefold()}:{int(port)}"

    def _save_settings_with_feedback(self):
        """保存抓包配置，失败时说明文件、原因和建议处理方式。"""

        try:
            self.settings = self.settings_manager.save(self.settings)
            # 保存会返回全新标准化字典，页面持有的 OpenWrt 配置引用必须同步更新，
            # 否则后续高级 Pin 和内部标签仍读取保存前旧对象。
            self.openwrt_tab.settings = self.settings["openwrt"]
            self.openwrt_tab.capture_page.settings = self.settings["openwrt"]
            return True
        except OSError as exc:
            MessageDialog(
                "抓包设置保存失败",
                f"无法写入抓包配置：{self.settings_manager.path}\n\n原因：{exc}\n\n"
                "请确认 WinBox 程序目录可写、磁盘空间充足，并关闭占用该文件的软件后重试。",
                self,
            ).exec()
            return False

    def _save_info_font_delta(self, delta):
        """沿用主页面共享的信息文字缩放配置。"""

        manager = ConfigManager()
        config = manager.load()
        config.set("ui", "info_font_delta", str(delta))
        try:
            manager.save(config)
        except OSError as exc:
            self.info_panel.append_info(f"保存信息文字缩放失败：{exc}", "error")

    def set_light_theme(self, enabled, force=False):
        """应用主窗口主题；force 供主题文件整体切换时强制刷新。"""

        if not force and self.light_theme == bool(enabled):
            return
        self.style_mgr.set_light_theme(enabled)

    def apply_scale(self):
        """应用主窗口最新缩放管理器并刷新页面尺寸和字体。"""

        for panel in (self.info_panel, self.settings_info_panel):
            panel._scale_manager = self.scale_manager
        self.style_mgr.apply_scale()

    def has_background_activity(self):
        """返回常驻抓包服务是否忙，用于页面空闲回收判断。"""

        return self.capture_service.is_busy

    def dispose(self):
        """页面级空闲释放前断开长期服务信号，不停止后台抓包会话。"""

        try:
            self.capture_service.messageGenerated.disconnect(self.info_panel.append_info)
            self.capture_service.messageGenerated.disconnect(
                self.settings_info_panel.append_info
            )
            self.capture_service.openwrtFingerprintRequired.disconnect(
                self._confirm_openwrt_fingerprint
            )
        except (RuntimeError, TypeError):
            pass
