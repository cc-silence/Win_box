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
        expected = self.settings["openwrt"].get("trusted_host_fingerprints", {}).get(
            fingerprint_key,
            "",
        )
        if not self.capture_service.connect_openwrt_async(settings, expected):
            self.info_panel.append_info("当前已有抓包或连接任务，请等待完成后重试。", "warning")

    def _confirm_openwrt_fingerprint(self, result):
        """显示首次指纹确认，确认后保存并重新发起后台连接。"""

        settings = self.openwrt_tab.connection_settings()
        host = str(settings.get("host", "")).strip()
        port = int(settings.get("port", 22))
        if not confirm_host_fingerprint(
            self,
            host,
            port,
            result.key_type,
            result.fingerprint,
        ):
            self.capture_service.reject_openwrt_fingerprint()
            return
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
