"""WinBox 抓包主页面。"""

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QFrame, QTabWidget, QHBoxLayout

from modules.config_manager import ConfigManager
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.main_pages.info_panel import InfoPanel
from modules.main_pages.packet_capture.capture_page_styles import CapturePageStyleManager
from modules.main_pages.packet_capture.openwrt.openwrt_page import OpenWrtPage
from modules.main_pages.packet_capture.crack.crack_page import CrackPage
from modules.main_pages.packet_capture.vertical_tab_bar import VerticalTextTabBar
from modules.common_widgets.common_dialogs import MessageDialog
from modules.main_pages.packet_capture.openwrt.confirmation_helpers import confirm_host_fingerprint
from modules.main_pages.packet_capture.openwrt.confirmation_helpers import confirm_fingerprint_change
from modules.main_pages.packet_capture.openwrt.confirmation_helpers import confirm_radio_takeover
from modules.common_widgets.common_dialogs import ConfirmDialog


_PACKAGE_PURPOSES = {
    "aircrack-ng": "信号扫描、常规抓包",
    "hcxdumptool": "PMKID 抓包",
    "reaver": "WPS 秒 Pin",
    "openssh-sftp-server": "文件同步",
}


class PacketCapturePage(QFrame):
    """主窗口堆栈中的抓包页面，协调两个后端标签和共享信息面板。

    参数：capture_service 由 ResidentRuntime 长期持有；scale_manager 跟随主窗口缩放；
    settings_manager 可由测试注入。页面只装配 UI 和保存普通配置，不执行平台命令。
    副作用：构造时读取抓包配置并连接服务信号；页面销毁不会停止后台抓包服务。
    """

    TAB_KEYS = ("openwrt", "crack")

    def __init__(self, capture_service, parent=None, scale_manager=None, settings_manager=None,
                 crack_service=None, light_theme=False):
        super().__init__(parent)
        self.setObjectName("packetCapturePage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.capture_service = capture_service
        if crack_service is None:
            from modules.crack_services.crack_service import CrackService
            crack_service = CrackService(self)
        self.crack_service = crack_service
        self.scale_manager = scale_manager
        self.settings_manager = settings_manager or CaptureSettingsManager()
        self.settings = self.settings_manager.load()
        self._navigation_dirty = False
        self.light_theme = bool(light_theme)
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
            "跑包模式用本机 hashcat 跑已导入的握手包（22000/HCCAPX），密码明文只在结果弹窗与结果文件出现。\n"
            "OpenWrt 模式将通过 SSH 控制已授权设备，抓包结果保存为 PCAPNG，并生成 22000。\n"
            "主动断连默认开启，启动定向任务时会如实说明本次行为。",
        )
        self.settings_info_panel = self._create_info_panel(
            saved_font_delta,
            "路由器登录、设备检测和依赖安装信息会显示在这里。",
            "等待登录 OpenWrt 路由器。\n\n"
            "登录后会显示设备探测、SFTP 和抓包依赖检查结果。\n"
            "依赖安装失败时，详细原因和处理建议也会保留在这里。",
        )
        self.signal_info_panel = self._create_info_panel(
            saved_font_delta, "路由器信号管理信息", "",
        )
        self.crack_info_panel = self._create_info_panel(
            saved_font_delta,
            "跑包导入与任务信息会显示在这里。",
            "导入握手包后在这里看校验结论；跑包进度、速度与结果也会留在这里。",
        )
        self.crack_settings_info_panel = self._create_info_panel(
            saved_font_delta,
            "设备探测与基准测试信息会显示在这里。",
            "CPU 使用内置 OpenSSL 字典后端，无需 OpenCL；GPU 使用 Hashcat。检测设备和性能测试按当前 CPU/GPU 选择执行，CPU 适合小字典。",
        )
        self.wordlist_info_panel = self._create_info_panel(
            saved_font_delta, "字典任务进度、备份位置和错误信息会显示在这里。", "",
        )
        self.conversion_info_panel = self._create_info_panel(
            saved_font_delta, "格式能力、来源转换结果及错误会显示在这里。", "",
        )
        self.crack_service.configure_state(self.settings_manager)
        self.crack_tab = CrackPage(
            self.crack_service,
            self.settings["crack"],
            self.crack_info_panel,
            self.tabs,
            settings_info_panel=self.crack_settings_info_panel,
            tools_info_panel=self.wordlist_info_panel,
            conversion_info_panel=self.conversion_info_panel,
        )
        self.crack_service.update_preferences(self.crack_tab.collect_settings())
        self.openwrt_tab = OpenWrtPage(
            self.capture_service,
            self.settings["openwrt"],
            self.info_panel,
            self.settings_info_panel,
            self.tabs,
            signal_info_panel=self.signal_info_panel,
        )
        self.tabs.addTab(self.openwrt_tab, "路由器抓包")
        self.tabs.addTab(self.crack_tab, "跑包")
        # 每次进入抓包都先停在路由器抓包，不再恢复上次停留的跑包页。
        self.tabs.setCurrentIndex(0)
        self.root_layout.addWidget(self.tabs, 1)

        self.tabs.currentChanged.connect(self._save_current_tab)
        self.crack_tab.settingsChanged.connect(self._save_crack_settings)
        self.crack_tab.navigationChanged.connect(self._save_crack_settings)
        self.crack_tab.actionRequested.connect(self._handle_crack_action)
        self.crack_tab.deleteTargets.connect(self._delete_crack_targets)
        self.crack_tab.retryTargets.connect(self._retry_crack_targets)
        self.crack_tab.clearFinished.connect(self._clear_finished_crack_targets)
        self.crack_tab.exportTargets.connect(self._export_crack_targets)
        self.crack_service.messageGenerated.connect(self.crack_info_panel.append_info)
        self.crack_service.settingsMessageGenerated.connect(self._append_crack_settings_info)
        self.crack_service.presetsCompleted.connect(self._show_presets_completed_notice)
        self.crack_service.taskFinishedNotice.connect(self._show_crack_result_notice)
        self.crack_service.passwordFound.connect(self._show_crack_password)
        self.crack_service.targetsChanged.connect(self._save_crack_settings)
        self.crack_service.resultDirectoryRequested.connect(self._open_crack_result_directory)
        self.openwrt_tab.settingsChanged.connect(self._save_openwrt_settings)
        self.openwrt_tab.actionRequested.connect(self._handle_openwrt_action)
        # 已抓名单进常驻服务内存；记/清后由服务信号触发同一套配置保存链落盘。
        # 设置页构造时内存还是空的，载完必须手动刷一次按钮，否则有记录也一直灰着。
        self.capture_service.set_verified_history(
            self.settings.get("openwrt", {}).get("verified_bssids", {}), initial_only=True,
        )
        self.capture_service.verified_results.configure_store(self.settings_manager)
        self.settings["openwrt"]["verified_bssids"] = self.capture_service.verified_history_snapshot()
        self.openwrt_tab.settings_page._refresh_history_button()
        self.capture_service.verifiedHistoryChanged.connect(
            self._on_verified_history_changed
        )
        self.capture_service.taskFinishedNotice.connect(self._show_task_result_notice)
        self.capture_service.takeoverProbeFinished.connect(self._on_takeover_probe_finished)
        # 射频预检的待认领请求（probe_id, 设置副本, 勾选快照），结果过期直接丢弃。
        self._pending_takeover_probe = None
        self.capture_service.openwrtFingerprintRequired.connect(
            self._confirm_openwrt_fingerprint
        )
        self.capture_service.messageGenerated.connect(self.info_panel.append_info)
        if self.capture_service.openwrt_snapshot.auto_summary:
            self.info_panel.append_info(self.capture_service.openwrt_snapshot.auto_summary, "info")
        self.capture_service.settingsMessageGenerated.connect(
            self.settings_info_panel.append_info
        )
        self.style_mgr.set_light_theme(self.light_theme)

    def _append_crack_settings_info(self, text, level):
        """检测与基准共用显示过滤，服务原始消息保持不变。"""
        from modules.main_pages.packet_capture.crack.diagnostic_display import format_settings_diagnostic
        self.crack_settings_info_panel.append_info(format_settings_diagnostic(text), level)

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
        """标签切换后保存最后页面；切回路由器抓包时内层回到登录页。

        只写普通偏好，不影响正在运行的抓包服务。
        """

        if 0 <= index < len(self.TAB_KEYS):
            if self.TAB_KEYS[index] == "openwrt":
                self.openwrt_tab.tabs.setCurrentIndex(0)
            self._save_settings_with_feedback()

    def _show_task_result_notice(self, title, text):
        """任务终局弹窗告知最终结果，主线程调用，不展示敏感内容。"""

        MessageDialog(str(title), str(text), self).exec()

    def _save_crack_settings(self, navigation=None):
        """保存跑包普通设置；目标账本由跑包状态存储独占，不含密码。"""

        if navigation is not None:
            # 导航先留在页面状态，随下一次设置保存或页面释放一次落盘。
            self.settings["crack"]["last_tab"] = navigation
            self._navigation_dirty = True
            return
        self.settings["crack"].update(self.crack_tab.collect_settings())
        self.crack_service.update_preferences(self.settings["crack"])
        self._save_settings_with_feedback()

    def _retry_crack_targets(self, indexes):
        """把选中的目标打回待跑；正在跑的不动。"""

        if self.crack_service.reset_targets(tuple(indexes or ())):
            self._save_crack_settings()
            self.crack_info_panel.append_info("已清除选中信号状态，密码与完成记录保留。", "info")

    def _clear_finished_crack_targets(self, status):
        """确认后仅清除指定终态；取消不保存也不清理文件。"""
        if self.crack_service.is_busy or status not in {"cracked", "exhausted"}:
            return
        count = sum(t.status == status for t in self.crack_service.snapshot.targets)
        title = "清除已跑出" if status == "cracked" else "清除已跑完"
        if not count or ConfirmDialog(title, f"从名单移除 {count} 个匹配信号？\n原始包和结果文件保留。", self).exec() != ConfirmDialog.Accepted:
            return
        removed = self.crack_service.clear_finished(status)
        if removed:
            self._save_crack_settings()
            self.crack_info_panel.append_info(f"已清空 {removed} 个已完成目标。", "info")

    def _crack_settings(self):
        """返回跑包页当前配置并同步保存，确保任务读到最新选择。"""

        self._save_crack_settings()
        return self.crack_tab.collect_settings()

    def _handle_crack_action(self, action):
        """在主线程处理跑包页动作；确认与配置保存都在 worker 启动前完成。"""

        if action == "reset_exhausted":
            if self.crack_service.is_busy:
                return
            identities = tuple(t.target_id for t in self.crack_service.snapshot.targets
                               if t.status == "exhausted")
            if identities and ConfirmDialog("清除已跑完信号状态",
                    f"将 {len(identities)} 个已跑完信号恢复为待跑？\n密码、已跑字典预设和字典完成记录保留。",
                    self).exec() == ConfirmDialog.Accepted:
                self.crack_service.reset_targets(identities)
            return
        if action in {"remove_cracked", "remove_exhausted"}:
            self._clear_finished_crack_targets("cracked" if action == "remove_cracked" else "exhausted")
            return
        if action == "import_folder":
            directory = QFileDialog.getExistingDirectory(self.window(), "导入文件夹", self._crack_import_start_dir("import_folder_dir"))
            if directory:
                self.crack_service.prepare_import_async((directory,), self._crack_settings())
            return
        if action == "import":
            self._import_crack_files()
            return
        if action == "start":
            settings = self._crack_settings()
            # 拒绝原因由服务逐条播报，这里不再补笼统提示。
            self.crack_service.start_async(settings)
            return
        if action == "pause":
            if not self.crack_service.set_paused(True):
                self.crack_info_panel.append_info("当前没有可暂停的跑包任务。", "warning")
            return
        if action == "resume":
            if not self.crack_service.set_paused(False):
                self.crack_info_panel.append_info("当前没有可继续的跑包任务。", "warning")
            return
        if action == "stop":
            if not self.crack_service.stop_async():
                self.crack_info_panel.append_info("当前没有运行中的跑包任务。", "warning")
            return
        if action == "clear":
            removed = self.crack_service.clear_targets()
            if removed:
                self._save_crack_settings()
            self.crack_info_panel.append_info(
                f"已清空 {removed} 个未开始目标。" if removed else "没有可清空的未开始目标。", "info")
            return
        if action == "open_output_dir":
            self._open_crack_output_dir()
            return
        if action == "probe_devices":
            settings = self.crack_tab.collect_settings()
            if not self.crack_service.probe_devices_async(settings.get("hashcat_path", ""), settings):
                self.crack_settings_info_panel.append_info("跑包服务忙，稍后再试。", "warning")
            return
        if action == "benchmark":
            settings = self.crack_tab.collect_settings()
            if not self.crack_service.benchmark_async(settings.get("hashcat_path", ""), settings):
                self.crack_settings_info_panel.append_info("跑包服务忙，稍后再试。", "warning")
            return
        if action == "note_no_gpu":
            self.crack_settings_info_panel.append_info(
                "已检测到 CPU，未检测到兼容 GPU，已切到 CPU；GPU 是否可用取决于硬件、计算运行时及虚拟机透传情况。", "warning")
            return
        self.crack_info_panel.append_info(f"功能尚未接入：{action}", "warning")

    def _delete_crack_targets(self, indexes):
        """删除选中的跑包目标；正在跑的不动，删除后自动保存。"""

        removed = self.crack_service.remove_targets(tuple(indexes or ()))
        if removed:
            self._save_crack_settings()
            self.crack_info_panel.append_info(f"已删除 {removed} 个目标。", "info")

    @staticmethod
    def _export_default_dir(output_dir):
        """导出弹窗默认目录；已是导出包结尾不再追加，保证幂等。"""

        from pathlib import Path

        try:
            base = Path(str(CaptureSettingsManager.resolve_path(output_dir)))
            if base.name.casefold() == "导出包":
                return str(base)
            base = CaptureSettingsManager.normalized_crack_output_dir(output_dir)
        except (OSError, ValueError):
            return str(Path.home())
        if base.name.casefold() != "导出包":
            base = base / "导出包"
        return str(base)

    def _export_crack_targets(self, indexes):
        """右键导出选中的跑包目标；格式由用户在弹窗选择。"""

        from modules.crack_services.export_package import ExportBackgroundJob
        from modules.main_pages.packet_capture.crack.export_dialog import ExportPackageDialog, ExportProgressDialog

        if self.crack_service.is_busy or self.crack_service._shutting_down:
            self.crack_info_panel.append_info("跑包服务忙，稍后再导出。", "warning")
            return
        selected = set(indexes or ())
        targets = tuple(target for target in self.crack_service.snapshot.targets if target.target_id in selected)
        if not targets:
            return
        settings = self.crack_tab.collect_settings()
        default_dir = self._export_default_dir(settings.get("output_dir"))
        preflight = ExportBackgroundJob("preflight", (targets,))
        progress = ExportProgressDialog(preflight, self.crack_service, self.window())
        try:
            if progress.exec() != progress.Accepted:
                return
        finally:
            progress.deleteLater()
        dialog = ExportPackageDialog(targets, default_dir, self.window(), preflight.result)
        if dialog.exec() != ExportPackageDialog.Accepted:
            dialog.deleteLater()
            return
        picked = dialog.result()
        allow_partial = dialog.allow_partial
        dialog.deleteLater()
        if picked is None:
            return
        fmt, out_dir = picked
        job = ExportBackgroundJob("export", (targets, fmt, out_dir, allow_partial))
        progress = ExportProgressDialog(job, self.crack_service, self.window())
        try:
            progress.exec()
        finally:
            progress.deleteLater()

    def _import_crack_files(self):
        """选择握手文件并导入；cap 信号名先按包内信标自动识别，缺失才弹窗。

        22000/hccapx 的信号名就在文件内容里，无需确认；主线程只做轻量预扫，
        重活仍进后台。
        """

        from pathlib import Path

        from modules.crack_services.hash_import import supported_file_patterns

        suffixes = " ".join(supported_file_patterns())
        selected, _ = QFileDialog.getOpenFileNames(
            self.window(), "导入握手包", self._crack_import_start_dir(),
            f"握手包 ({suffixes});;所有文件 (*.*)")
        if not selected:
            return
        settings = self._crack_settings()
        self.crack_service.prepare_import_async(selected, settings)

    def _crack_import_start_dir(self, key="import_dir"):
        """导入框起始目录：上次位置 > 抓包保存路径 > 系统下载，不存在自动降级。"""

        candidates = []
        try:
            candidates.append(str(CaptureSettingsManager.resolve_path(
                self.settings.get("crack", {}).get(key, ""))))
        except (OSError, ValueError):
            pass
        try:
            candidates.append(str(CaptureSettingsManager.normalized_output_dir(
                self.settings.get("openwrt", {}).get("output_dir", ""))))
        except (OSError, ValueError):
            pass
        for candidate in candidates:
            if candidate and Path(candidate).is_dir():
                return candidate
        downloads = Path.home() / "Downloads"
        return str(downloads if downloads.is_dir() else Path.home())

    def _show_crack_password(self, display, result_file, key):
        """一次性取走密码并弹窗展示；关闭即忘，不写日志。"""

        from modules.main_pages.packet_capture.crack.result_dialog import CrackResultDialog

        password = self.crack_service.take_found_password(key)
        dialog = CrackResultDialog(display, password, result_file)
        self.crack_service.completion_action.show_result(dialog)

    def _show_crack_result_notice(self, title, text):
        """完成摘要非模态显示，不阻塞服务终局和电源倒计时。"""
        self.crack_service.completion_action.show_result(MessageDialog(str(title), str(text)))

    def _show_presets_completed_notice(self):
        """勾选预设全部已跑过时弹窗告知，避免误以为任务已启动。"""
        self.crack_service.completion_action.show_result(
            MessageDialog("跳过跑包", "已勾选的预设均已跑完，跳过跑包。\n需要重跑请先清除已跑字典预设记录。"))

    def _open_crack_result_directory(self, directory):
        """响应已保存结果的目录请求，打开失败只在信息窗报告。"""
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(directory)):
            self.crack_info_panel.append_info(f"打开结果目录失败：{directory}。请手动检查目录。", "error")

    def _open_crack_output_dir(self):
        """打开跑包结果保存目录；目录不存在则先创建，无效则明确提示。"""

        from pathlib import Path

        settings = self.crack_tab.collect_settings()
        try:
            directory = Path(
                str(CaptureSettingsManager.normalized_crack_output_dir(settings.get("output_dir")))
            )
            directory.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self.crack_info_panel.append_info(f"结果目录无效：{exc}", "error")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
            self.crack_info_panel.append_info(f"打开保存目录失败：{directory}", "error")

    def _save_openwrt_settings(self):
        """保存 OpenWrt 普通设置，明确不收集密码控件内容。"""

        self.settings["openwrt"].update(self.openwrt_tab.collect_settings())
        # 已抓名单由常驻服务维护，这里合并后一起落盘，不经过页面表单。
        self.settings["openwrt"]["verified_bssids"] = (
            self.capture_service.verified_history_snapshot()
        )
        self._save_settings_with_feedback()

    def _on_verified_history_changed(self, history):
        """常驻服务已保存历史，页面只同步内存，防止其他设置保存时写回旧名单。"""
        self.settings["openwrt"]["verified_bssids"] = history

    def _handle_openwrt_action(self, action):
        """在主线程处理 OpenWrt 页面动作，确认和配置保存都在 worker 启动前完成。"""

        if action == "fingerprint_preference_changed":
            # 用户取消“保存此设备的主机指纹”时，必须同时移除当前设备的旧记录。
            # 否则连接器仍会读取旧指纹，把用户主动改为临时信任误判成主机指纹变化。
            connection = self.openwrt_tab.login_page.connection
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
        if action == "clear_verified_history":
            count = len(self.capture_service.verified_history_snapshot())
            if count <= 0:
                self.info_panel.append_info("当前没有已抓可用包记录，无需清除。", "info")
                return
            if ConfirmDialog(
                "清除已抓可用包记录",
                f"将清除 {count} 条已抓出可用包的信号记忆，状态列恢复为待处理。\n\n"
                "只删记忆名单，不删除任何包文件；下次抓出可用包会重新记住。",
                self,
                yes_text="确认清除",
                no_text="取消",
            ).exec() != ConfirmDialog.Accepted:
                return
            # 清空方法内部已发名单变更信号，保存链自动落盘，这里不再重复保存。
            removed = self.capture_service.clear_verified_history()
            self.info_panel.append_info(f"已清除 {removed} 条已抓可用包记录。", "success")
            return
        if action == "scan":
            self._start_openwrt_scan()
            return
        if action == "pmkid":
            self._start_openwrt_pmkid()
            return
        if action == "handshake":
            self._start_openwrt_handshake()
            return
        if action == "auto_handshake":
            from modules.main_pages.packet_capture.openwrt.auto_handshake_action import start_auto_handshake
            start_auto_handshake(self)
            return
        if action == "password":
            self._start_openwrt_password()
            return
        if action in {"pause_password", "resume_password"}:
            self.capture_service.set_openwrt_password_paused(action == "pause_password")
            return
        if action == "wps":
            self._start_openwrt_wps("second")
            return
        if action == "advanced_wps_confirmed":
            dialog_mode = str(
                (self.settings.get("openwrt", {}) or {}).get("wps_defaults", {}).get("mode", "normal")
            )
            self._start_openwrt_wps(
                {"normal": "normal", "quick": "second", "offline": "offline"}.get(dialog_mode, "normal")
            )
            return
        if action == "install_dependencies":
            self._install_openwrt_dependencies()
            return
        if action == "uninstall_dependencies":
            self._uninstall_openwrt_dependencies()
            return
        if action == "open_output_dir":
            self._open_output_dir()
            return
        if action == "stop":
            if self.capture_service.cancel_openwrt_task():
                task_type = self.capture_service.openwrt_snapshot.task_type.value
                if task_type.startswith("pmkid_"):
                    task_name = "PMKID 任务"
                elif task_type == "handshake":
                    task_name = "定向任务"
                elif task_type == "auto_handshake":
                    task_name = "自动抓包"
                elif task_type == "password_verify":
                    task_name = "猜密码任务"
                elif task_type == "wps":
                    task_name = "WPS 任务"
                else:
                    task_name = "Wi-Fi 扫描"
                self.info_panel.append_info(
                    f"正在停止{task_name}并清理路由器临时资源...",
                    "info",
                )
            return
        if action != "connect":
            # 其他功能尚未接后端，按钮应保持禁用；这里保留防御性反馈，避免外部误触。
            # 反馈必须发到动作所在的页面信息窗（设置页动作进设置信息窗），否则用户
            # 在设置页点按钮，却要去常规页找日志。
            self._report_unhandled_action(action)
            return
        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value in {"connected", "disconnecting"}:
            if not self.capture_service.disconnect_openwrt_async():
                self.info_panel.append_info("当前有任务运行，暂时不能断开路由器。", "warning")
            return
        settings = self.openwrt_tab.connection_settings()
        # 登录瞬间直接读取当前可见密码框，不能只依赖 textChanged 曾经同步到服务内存。
        # 页面重建、凭据回显或 Qt 信号顺序变化时，界面已有密码仍必须能正常登录。
        password = self.openwrt_tab.login_page.connection.password_text()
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

    def _require_feature_dependencies(self, feature, display):
        """依赖缺失时弹窗指引去登录页安装；返回 True 表示已拦截。

        只拦明确 MISSING 的功能；从未检测过直接放行，由后端如实报错。
        """

        snapshot = self.capture_service.openwrt_snapshot
        for item in snapshot.dependencies:
            if item.key == feature and item.state.value == "missing":
                packages = "、".join(item.missing_packages or ()) or "对应软件包"
                if ConfirmDialog(
                    f"{display}缺少依赖",
                    f"{display}需要依赖：{packages}。\n\n请到“路由器登录”页安装依赖后再试。",
                    self,
                    yes_text="去登录页安装",
                    no_text="取消",
                ).exec() == ConfirmDialog.Accepted:
                    self.openwrt_tab.tabs.setCurrentIndex(0)
                return True
        return False

    @staticmethod
    def _local_wifi_link():
        """返回本机 Wi-Fi 连接的 (频段, 信号名)，有线/未连接/读失败返回空串。"""

        try:
            from modules.platform_services.windows_wifi_capture import get_connected_wifi_band
            band, ssid, _channel = get_connected_wifi_band()
            return str(band or ""), str(ssid or "")
        except Exception:
            return "", ""

    def _resolve_scan_band(self, settings):
        """本机 WiFi 与扫描同频时给换频段/继续扫两个选项，恒继续扫描。

        是按钮自动切换到另一频段并保存后扫描；否按钮和点 X 关闭都保持原频段扫描
        （用户自己换网，扫描本身无害、可随时停止）。撞不上直接返回。
        """

        band = "5G" if settings.get("band") == "5G" else "2.4G"
        local_band, local_ssid = self._local_wifi_link()
        if not local_band or local_band != band:
            return
        other = "2.4G" if band == "5G" else "5G"
        where = f"（{local_ssid}）" if local_ssid else ""
        if ConfirmDialog(
            "同频提醒",
            f"本机正连{band} WiFi{where}：扫描可以进行，但随后抓{band}的包会断开本机连接。\n\n"
            f"选“是”切换到{other}并扫描；选“否”保持{band}扫描（你自己把 WiFi 换到{other}后再抓包）。",
            self,
            yes_text=f"切换到{other}并扫描",
            no_text=f"保持{band}扫描",
        ).exec() == ConfirmDialog.Accepted:
            settings["band"] = other
            self.openwrt_tab.capture_page.tools.band_combo.setCurrentText(other)
            self._save_openwrt_settings()

    def _blocked_by_same_band(self, task_band, task_name):
        """本机 WiFi 与抓包频段相同时弹窗阻止，返回 True 表示已阻止。"""

        local_band, local_ssid = self._local_wifi_link()
        if not local_band or local_band != task_band:
            return False
        where = f"（{local_ssid}）" if local_ssid else ""
        other = "2.4G" if task_band == "5G" else "5G"
        message = (
            f"检测到本机正连{task_band} WiFi{where}，{task_name}会中断本机网络，已阻止启动。\n\n"
            f"请先把电脑切到{other} WiFi 后再开始。"
        )
        self.info_panel.append_info(message, "warning")
        MessageDialog("同频会断网", message, self).exec()
        return True

    def _start_openwrt_scan(self):
        """主线程确认无线运行态变更后启动扫描 worker。"""

        settings = self.openwrt_tab.connection_settings()
        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            message = "开始 Wi-Fi 扫描前，请先在“路由器登录”中登录 OpenWrt 路由器。"
            self.info_panel.append_info(message, "warning")
            self.settings_info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            # 用户确认提示后直接进入 SSH 设置，避免还要手动寻找登录入口。
            self.openwrt_tab.tabs.setCurrentIndex(0)
            self.openwrt_tab.login_page.connection.login_button.setFocus()
            return
        if self._require_feature_dependencies("scan", "信号扫描"):
            return
        self._resolve_scan_band(settings)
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
            message = "开始 PMKID 任务前，请先在“路由器登录”中登录 OpenWrt 路由器。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            self.openwrt_tab.tabs.setCurrentIndex(0)
            self.openwrt_tab.login_page.connection.login_button.setFocus()
            return
        if self._require_feature_dependencies("pmkid", "PMKID"):
            return
        settings = self.openwrt_tab.connection_settings()
        selected = tuple(point.bssid for point in snapshot.access_points if point.selected)
        if settings.get("mode") != "global" and not selected:
            message = "当前为手动过滤模式，请先在扫描结果表中勾选至少一个目标。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请选择目标", message, self).exec()
            return
        mode_text = "所选目标" if settings.get("mode") != "global" else "当前频段（全局）"
        band = "5G" if settings.get("band") == "5G" else "2.4G"
        if self._blocked_by_same_band(band, "PMKID 抓包"):
            return
        takeover = ({"needed": False} if settings.get("idle_radio_only", False)
                    else self._pmkid_takeover_need(snapshot, band))
        if takeover is None:
            message = "设备无线信息缺失，无法判断是否需要接管无线网卡，请重新连接后再试。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("信息缺失", message, self).exec()
            return
        if takeover["needed"]:
            if bool(settings.get("skip_radio_takeover_confirmation", False)):
                settings["allow_radio_takeover"] = True
            else:
                accepted, remember = confirm_radio_takeover(
                    self,
                    band,
                    "全频段跳频",
                    takeover["ap_channel"],
                )
                if not accepted:
                    return
                if remember:
                    settings["skip_radio_takeover_confirmation"] = True
                    self.settings["openwrt"]["skip_radio_takeover_confirmation"] = True
                    if not self._save_settings_with_feedback():
                        return
                settings["allow_radio_takeover"] = True
        if bool(settings.get("pmkid_active_beacon", False)):
            if ConfirmDialog(
                "开始 PMKID 任务（主动发射）",
                f"本次选择对{mode_text}进行限定时间的 PMKID 主动发射（beacon）采集。\n\n"
                "6.2.4 全局模式发射开放/隐藏及采集 ESSID 的信标，会暴露自身，需要驱动支持注入；"
                "关闭 AP/客户端交互，不发送去认证或解除关联帧。目标 beacon 会超出所选范围，"
                "6.3.5 wildcard beacon 与现有行为不等价，这两类组合会明确拒绝。\n\n"
                "接收白名单会漏收接收方属工具内置 16 个随机 OUI 的 M1，以及重放计数为 "
                "0xf000..0xfffe 的 M3；需要这些帧时请使用被动常规握手。\n\n"
                "请确认你拥有相关设备和网络的管理或测试授权。",
                self,
                yes_text="确认并开始",
                no_text="取消",
            ).exec() != ConfirmDialog.Accepted:
                return
        elif not takeover["needed"] and ConfirmDialog(
            "开始 PMKID 任务",
            f"将对{mode_text}进行限定时间的被动 PMKID 数据采集。\n\n"
            "后台核对 6.2.4/6.3.5 精确版本与能力；目标模式最多 32 个 BSSID。"
            "两版必需接收白名单仅保留信标、探测响应及普通/QoS EAPOL-Key，阻断主动响应触发帧。"
            "6.2.4 会漏收接收方属工具内置 16 个随机 OUI 的 M1，以及重放计数为 "
            "0xf000..0xfffe 的 M3；需要这些帧时请使用被动常规握手。"
            "接收 BPF 不等于发射过滤，不保证原始包及元数据只含目标；本地结果再次按目标整理。"
            "通过准入后不主动发射，不修改 UCI；任务结束后保留原始 PCAPNG，"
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

    @staticmethod
    def _pmkid_takeover_need(snapshot, band):
        """根据快照判断 PMKID 任务是否需要临时接管 radio。

        PMKID 全频段跳频，只要目标频段没有空闲 radio 就需要接管，与目标信道无关。
        参数：snapshot 是常驻服务快照；band 是目标频段。返回值：不需要接管返回
        {"needed": False}；需要返回 {"needed": True, "ap_channel"}；无线信息缺失
        返回 None。只读判断，不执行探测。
        """

        radios = [r for r in snapshot.device.radios if band in (r.bands or ())]
        if not radios:
            return None
        if any(r.free for r in radios):
            return {"needed": False}
        ap_channel = next((r.channel for r in radios if r.channel), 0)
        return {"needed": True, "ap_channel": ap_channel or "未知"}

    def _start_openwrt_handshake(self):
        """验证连接和目标后，在主线程确认授权并启动多目标定向任务。

        支持一次勾选多个目标：逐个抓取，最多循环指定轮数，某轮已出可跑包结论的
        目标不再重复。单目标与多目标走同一批量通道。
        """

        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            message = "开始定向任务前，请先在“路由器登录”中登录 OpenWrt 路由器。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            self.openwrt_tab.tabs.setCurrentIndex(0)
            self.openwrt_tab.login_page.connection.login_button.setFocus()
            return
        if self._require_feature_dependencies("handshake", "常规抓包"):
            return
        settings = self.openwrt_tab.connection_settings()
        selected = tuple(point.bssid for point in snapshot.access_points if point.selected)
        if not selected:
            message = "定向任务需要至少选择一个已扫描目标，请先扫描并在结果表中勾选目标。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请选择目标", message, self).exec()
            return
        target_points = [
            point for point in snapshot.access_points if point.bssid in selected
        ]
        # 同频拦截：任一目标频段撞本机 WiFi 就阻止，本机换网后重进。
        for task_band in sorted({str(point.band or "") for point in target_points}):
            if task_band and self._blocked_by_same_band(task_band, "常规抓包"):
                return
        if settings.get("idle_radio_only", False):
            # 严格模式由后台实时核实空闲，从不需要接管确认，直接进开始确认。
            self._launch_handshake_with_probe_result(dict(settings), selected, target_points, [])
            return
        probe_id = self.capture_service.probe_openwrt_takeover_async(dict(settings), selected)
        if not probe_id:
            self.info_panel.append_info("当前任务条件不满足或已有任务运行，不能开始定向任务。", "warning")
            return
        self._pending_takeover_probe = (probe_id, dict(settings), selected)
        self.info_panel.append_info("正在检测射频占用（只读普查，不修改路由器配置），请稍候…", "info")

    def _on_takeover_probe_finished(self, probe_id, entries, error, cancelled):
        """预检结果回主线程：凭 probe_id 认领，新鲜结论进确认框，过期直接丢弃。"""

        pending = self._pending_takeover_probe
        if pending is None or pending[0] != probe_id:
            return
        self._pending_takeover_probe = None
        settings, selected = pending[1], pending[2]
        if cancelled:
            self.info_panel.append_info("射频占用检测已取消。", "info")
            return
        if error:
            self.info_panel.append_info(f"射频占用检测失败：{error}", "warning")
            return
        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            self.info_panel.append_info("射频检测完成时连接已断开，请重新登录后再试。", "warning")
            return
        current = tuple(point.bssid for point in snapshot.access_points if point.selected)
        if set(current) != set(selected):
            self.info_panel.append_info("检测期间目标选择已变化，请重新开始定向任务。", "warning")
            return
        by_bssid = {str(entry.bssid).upper(): entry for entry in entries or ()}
        target_points = [
            point for point in snapshot.access_points if point.bssid in selected
        ]
        failed = []
        takeovers = []
        for point in target_points:
            entry = by_bssid.get(str(point.bssid).upper())
            if entry is None or getattr(entry, "error", ""):
                failed.append((point, "" if entry is None else entry.error))
                continue
            if getattr(entry, "need_takeover", False):
                takeovers.append({
                    "needed": True,
                    "band": point.band or "2.4G",
                    "target_channel": point.channel,
                    "ap_channel": getattr(entry, "phy_channel", 0) or "未知",
                })
        if failed:
            names = "、".join(
                f"{point.ssid or point.bssid}（{reason or '无普查结论'}）"
                for point, reason in failed[:3]
            )
            message = f"{names}：射频选卡失败，不能开始定向任务，请检查设备无线状态后重试。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("选卡失败", message, self).exec()
            return
        self._launch_handshake_with_probe_result(settings, selected, target_points, takeovers)

    def _launch_handshake_with_probe_result(self, settings, selected, target_points, takeovers):
        """凭新鲜普查结论走接管确认与开始确认，通过后启动多目标定向任务。

        参数：settings 是启动时冻结的设置副本（授权只写副本，不污染配置）；
        takeovers 是需接管的目标信息（空表示都不需要）。本方法仍在主线程弹框。
        """
        if takeovers:
            if bool(settings.get("skip_radio_takeover_confirmation", False)):
                settings["allow_radio_takeover"] = True
            else:
                accepted, remember = confirm_radio_takeover(
                    self,
                    "/".join(sorted({item["band"] for item in takeovers})),
                    f"{len(takeovers)} 个目标需要独立射频" if len(target_points) > 1 else f"信道 {takeovers[0]['target_channel']}",
                    next(
                        (str(item["ap_channel"]) for item in takeovers if item["ap_channel"]),
                        "未知",
                    ),
                )
                if not accepted:
                    return
                if remember:
                    settings["skip_radio_takeover_confirmation"] = True
                    self.settings["openwrt"]["skip_radio_takeover_confirmation"] = True
                    if not self._save_settings_with_feedback():
                        return
                settings["allow_radio_takeover"] = True
        # 单次确认：开关在设置页，这里按开关如实说明本次行为，不再加弹窗。
        names = [point.ssid or point.bssid for point in target_points[:3]]
        scope_text = "、".join(names)
        if len(target_points) > 3:
            scope_text += f"等 {len(target_points)} 个目标"
        if not bool(settings.get("skip_handshake_confirmation", False)):
            if bool(settings.get("active_deauth", False)):
                client_count = sum(len(getattr(point, "clients", ()) or ()) for point in target_points)
                if client_count:
                    start_text = (
                        f"将对 {scope_text} 的已发现及任务中后续发现的客户端逐个发送少量"
                        "去认证帧，迫使其短暂断线重连以产生握手；同时被动采集原始 CAP。\n\n"
                        "这些客户端会短暂断网（通常几秒自动恢复）。"
                        "只能用于自有或已获明确授权的网络。\n\n"
                        "请确认你拥有相关设备和网络的管理或测试授权。"
                    )
                else:
                    start_text = (
                        f"{scope_text}当前没有已发现的客户端，暂时被动等待；主动断连开关已开启，"
                        "任务中后续发现客户端时仍会发送少量去认证帧，使其短暂断线重连。"
                        "全程未发现客户端才不会发送。只能用于自有或已获明确授权的网络；"
                        "任务结束后只保留含可跑包组合的原始 CAP。\n\n"
                        "请确认你拥有相关设备和网络的管理或测试授权。"
                    )
                dialog = ConfirmDialog(
                    "开始定向任务",
                    start_text,
                    self,
                    yes_text="确认并开始",
                    no_text="取消",
                    remember_option_text="下次不再提示",
                )
                if dialog.exec() != ConfirmDialog.Accepted:
                    return
                if dialog.remember_checked:
                    settings["skip_handshake_confirmation"] = True
                    self.settings["openwrt"]["skip_handshake_confirmation"] = True
                    if not self._save_settings_with_feedback():
                        return
            else:
                dialog = ConfirmDialog(
                    "开始定向任务",
                    f"将对{scope_text}进行限定时间的定向数据采集，逐个抓取，最多循环指定轮数。\n\n"
                    "当前实现为被动等待，不执行主动断连，不修改 UCI；任务结束后只保留含可跑包组合的原始 CAP，"
                    "凑不出组合的不保留，在转换验证完成前不代表已经获得有效结果。\n\n"
                    "请确认你拥有相关设备和网络的管理或测试授权。",
                    self,
                    yes_text="确认并开始",
                    no_text="取消",
                    remember_option_text="下次不再提示",
                )
                if dialog.exec() != ConfirmDialog.Accepted:
                    return
                if dialog.remember_checked:
                    settings["skip_handshake_confirmation"] = True
                    self.settings["openwrt"]["skip_handshake_confirmation"] = True
                    if not self._save_settings_with_feedback():
                        return
        try:
            settings["resolved_output_dir"] = str(
                CaptureSettingsManager.normalized_output_dir(settings.get("output_dir"))
            )
        except Exception as exc:
            self.info_panel.append_info(f"结果目录无效：{exc}", "error")
            return
        if not self.capture_service.capture_openwrt_handshakes_async(settings, selected):
            self.info_panel.append_info("当前任务条件不满足或已有任务运行，不能开始定向任务。", "warning")

    def _start_openwrt_password(self):
        """验证连接、目标和字典后，在主线程确认授权并启动在线密码验证。

        支持一次勾选多个目标：逐个试字典，找到即写结果文件。候选密码永不进日志
        和消息，成功只报文件路径。路由器无线配置会被临时修改，结束自动恢复。
        """

        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            message = "开始猜密码前，请先在“路由器登录”中登录 OpenWrt 路由器。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            self.openwrt_tab.tabs.setCurrentIndex(0)
            self.openwrt_tab.login_page.connection.login_button.setFocus()
            return
        if self._require_feature_dependencies("password", "猜密码"):
            return
        settings = self.openwrt_tab.connection_settings()
        selected = tuple(point.bssid for point in snapshot.access_points if point.selected)
        if not selected:
            message = "猜密码需要至少选择一个已扫描目标，请先扫描并在结果表中勾选目标。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请选择目标", message, self).exec()
            return
        bands = sorted(
            {str(point.band or "") for point in snapshot.access_points if point.bssid in selected}
        )
        for task_band in bands:
            if task_band and self._blocked_by_same_band(task_band, "猜密码"):
                return
        dictionary = str(settings.get("password_dictionary") or "").strip()
        if not dictionary or not Path(dictionary).is_file():
            message = "密码字典不存在，请先在“设置 → 猜密码设置”中选择字典文件。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请选择字典", message, self).exec()
            self.openwrt_tab.tabs.setCurrentIndex(3)
            return
        names = [
            point.ssid or point.bssid
            for point in snapshot.access_points
            if point.bssid in selected
        ][:3]
        scope_text = "、".join(names)
        if len(selected) > 3:
            scope_text += f"等 {len(selected)} 个目标"
        if ConfirmDialog(
            "开始猜密码（高风险）",
            f"将对{scope_text}逐个在线试字典密码。\n\n"
            "路由器会被临时改成客户端去连目标：无线配置先备份、结束自动恢复；"
            "期间路由器自身 Wi-Fi 会中断，耗时很长（每个密码约十几秒）。"
            "只能用于自有或已获明确授权的网络。\n\n"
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
        if not self.capture_service.capture_openwrt_password_async(settings, selected):
            self.info_panel.append_info("当前任务条件不满足或已有任务运行，不能开始猜密码。", "warning")

    def _start_openwrt_wps(self, mode):
        """验证连接、目标与同频后，在主线程确认授权并启动 WPS 任务。

        参数 mode 是 second/normal/offline/combo。耗时很长且部分路由器会锁定
        WPS，只测自有或已获明确授权的网络。
        """

        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            message = "开始 WPS 前，请先在“路由器登录”中登录 OpenWrt 路由器。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            self.openwrt_tab.tabs.setCurrentIndex(0)
            self.openwrt_tab.login_page.connection.login_button.setFocus()
            return
        settings = self.openwrt_tab.connection_settings()
        selected = tuple(point.bssid for point in snapshot.access_points if point.selected)
        if not selected:
            message = "WPS 需要至少选择一个已扫描目标，请先扫描并在结果表中勾选支持 WPS 的目标。"
            self.info_panel.append_info(message, "warning")
            MessageDialog("请选择目标", message, self).exec()
            return
        bands = sorted(
            {str(point.band or "") for point in snapshot.access_points if point.bssid in selected}
        )
        for task_band in bands:
            if task_band and self._blocked_by_same_band(task_band, "WPS"):
                return
        names = [
            point.ssid or point.bssid
            for point in snapshot.access_points
            if point.bssid in selected
        ][:3]
        scope_text = "、".join(names)
        if len(selected) > 3:
            scope_text += f"等 {len(selected)} 个目标"
        mode_text = {"normal": "常规 Pin", "second": "秒 Pin", "offline": "离线 Pin"}.get(mode, "组合 Pin")
        if ConfirmDialog(
            f"开始{mode_text}（高风险）",
            f"将对{scope_text}逐个跑 {mode_text}。\n\n"
            "耗时很长（分钟到小时级），期间占用无线网卡；部分路由器会锁定 WPS，"
            "导致后续正常连接都受影响。只能用于自有或已获明确授权的网络。\n\n"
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
        if not self.capture_service.capture_openwrt_wps_async(settings, selected, mode):
            self.info_panel.append_info("当前任务条件不满足或已有任务运行，不能开始 WPS。", "warning")

    def _install_openwrt_dependencies(self):
        """主线程列出缺失包并确认后启动后台安装；播报进设置信息窗。"""

        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            message = "安装路由器依赖前，请先在“路由器登录”中登录 OpenWrt 路由器。"
            self.settings_info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            return
        missing = []
        for item in snapshot.dependencies:
            for package in item.missing_packages or ():
                if package not in missing:
                    missing.append(str(package))
        if not missing:
            self.settings_info_panel.append_info("路由器依赖齐全，无需安装。", "success")
            return
        settings = self.openwrt_tab.connection_settings()
        if ConfirmDialog(
            "安装路由器依赖",
            "将在路由器上安装：" + "、".join(missing) + "。\n\n"
            "抓包包体积较大，逐包安装耗时较长（数分钟）；安装中不要断电或重启路由器，"
            "也不要在其他界面操作路由器。只装列表中的包，不升级已有软件、不改任何配置。\n\n"
            "路由器能上网时直接安装；上不了网时自动改用本机下载安装"
            "（需要这台电脑能联网）。",
            self,
            yes_text="确认安装",
            no_text="取消",
        ).exec() != ConfirmDialog.Accepted:
            return
        features = settings.get("enabled_features", {})
        if not self.capture_service.dependency_service.install_async(features):
            self.settings_info_panel.append_info(
                "当前已有任务运行或连接已断开，不能开始安装。", "warning")

    def _uninstall_openwrt_dependencies(self):
        """主线程列出已装包并确认后启动后台卸载；播报进设置信息窗。"""

        snapshot = self.capture_service.openwrt_snapshot
        if snapshot.connection_state.value != "connected":
            message = "卸载路由器依赖前，请先在“路由器登录”中登录 OpenWrt 路由器。"
            self.settings_info_panel.append_info(message, "warning")
            MessageDialog("请先登录路由器", message, self).exec()
            return
        installed = self.capture_service.dependency_service.installed_packages(
            snapshot.dependencies)
        if not installed:
            self.settings_info_panel.append_info("路由器上没有可卸载的抓包依赖。", "success")
            return
        from modules.main_pages.packet_capture.openwrt.package_select_dialog import (
            PackageSelectDialog,
        )
        extra = ""
        if "openssh-sftp-server" in installed:
            extra = "\n\n注意：卸掉文件同步后它不可用，重装即恢复；SSH 命令通道不受影响。"
        items = [(name, _PACKAGE_PURPOSES.get(name, "")) for name in installed]
        dialog = PackageSelectDialog(
            "卸载路由器依赖",
            "勾选要卸载的软件包，只卸这几个具名工具包，不碰依赖库、不升级其他软件、"
            "不改任何配置；卸载中不要断电或重启路由器。" + extra,
            items,
            self,
        )
        if dialog.exec() != PackageSelectDialog.Accepted:
            return
        selected = dialog.selected_packages()
        if not selected:
            self.settings_info_panel.append_info("未选择任何软件包。", "info")
            return
        settings = self.openwrt_tab.connection_settings()
        features = settings.get("enabled_features", {})
        if not self.capture_service.dependency_service.uninstall_async(features, selected):
            self.settings_info_panel.append_info(
                "当前已有任务运行或连接已断开，不能开始卸载。", "warning")
    def _report_unhandled_action(self, action):
        """未接入动作的防御性反馈，发到动作所在的页面信息窗。"""

        panel = self.info_panel
        if action in {"install_dependencies"}:
            settings_panel = self.openwrt_tab.login_page.info_panel
            if settings_panel is not None:
                panel = settings_panel
        panel.append_info(f"功能尚未接入：{action}", "warning")

    def _open_output_dir(self):
        """打开抓包结果保存目录；目录不存在则先创建，无效则明确提示。"""

        from pathlib import Path

        settings = self.openwrt_tab.connection_settings()
        try:
            directory = Path(
                str(CaptureSettingsManager.normalized_output_dir(settings.get("output_dir")))
            )
            directory.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self.info_panel.append_info(f"结果目录无效：{exc}", "error")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
            self.info_panel.append_info(f"打开保存目录失败：{directory}", "error")

    def _confirm_openwrt_fingerprint(self, result):
        """显示指纹确认，确认后保存并重新发起后台连接。

        指纹变化时展示新旧指纹供核对；用户接受即替换保存（否则下次还拦），
        这本身就是替换授权，不再看“记住密码”一类的长期保存开关。
        """

        settings = self.openwrt_tab.connection_settings()
        host = str(settings.get("host", "")).strip()
        port = int(settings.get("port", 22))
        if getattr(result, "status", "") == "fingerprint_changed":
            if not confirm_fingerprint_change(
                self,
                host,
                port,
                result.key_type,
                getattr(result, "expected_fingerprint", ""),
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
            return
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
            self.settings["crack"]["wordlist_tools"] = self.crack_service.wordlist_tools.preferences
            self.settings["crack"]["handshake_conversion"] = self.crack_service.handshake_conversion.preferences
            self.settings = self.settings_manager.save(self.settings)
            self._navigation_dirty = False
            # 保存会返回全新标准化字典，页面持有的 OpenWrt 配置引用必须同步更新，
            # 否则后续高级 Pin 和内部标签仍读取保存前旧对象。
            self.openwrt_tab.settings = self.settings["openwrt"]
            self.openwrt_tab.capture_page.settings = self.settings["openwrt"]
            self.crack_tab.settings = self.settings["crack"]
            return True
        except OSError as exc:
            MessageDialog(
                "抓包设置保存失败",
                f"无法写入抓包配置：{self.settings_manager.storage_hint()}\n\n原因：{exc}\n\n"
                "只有主副本写入失败才会报错；请确认磁盘空间充足、用户配置目录可写，"
                "并关闭占用配置文件的软件后重试。（软件目录只读不影响保存）",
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

        for panel in (self.info_panel, self.settings_info_panel, self.signal_info_panel,
                        self.crack_info_panel, self.crack_settings_info_panel, self.wordlist_info_panel, self.conversion_info_panel):
            panel._scale_manager = self.scale_manager
        self.style_mgr.apply_scale()

    def has_background_activity(self):
        """返回常驻抓包或跑包服务是否忙，用于页面空闲回收判断。"""

        return self.capture_service.is_busy or self.crack_service.has_activity

    def dispose(self):
        """页面级空闲释放前断开长期服务信号，不停止后台抓包与跑包会话。"""

        if self._navigation_dirty:
            try:
                self.settings_manager.save_crack_navigation(self.settings["crack"]["last_tab"])
                self._navigation_dirty = False
            except (OSError, ValueError) as exc:
                self.crack_info_panel.append_info(f"保存标签位置失败：{exc}；请检查配置文件及目录权限。", "error")
        self.openwrt_tab.settings_page.cancel_preview()
        self.openwrt_tab.dispose()
        self.crack_tab.dispose()
        self.capture_service.verifiedHistoryChanged.disconnect(self._on_verified_history_changed)
        self.capture_service.taskFinishedNotice.disconnect(self._show_task_result_notice)
        try:
            self.capture_service.messageGenerated.disconnect(self.info_panel.append_info)
            self.capture_service.settingsMessageGenerated.disconnect(
                self.settings_info_panel.append_info
            )
            self.capture_service.openwrtFingerprintRequired.disconnect(
                self._confirm_openwrt_fingerprint
            )
            self.crack_service.messageGenerated.disconnect(self.crack_info_panel.append_info)
            self.crack_service.settingsMessageGenerated.disconnect(self._append_crack_settings_info)
            self.crack_service.taskFinishedNotice.disconnect(self._show_crack_result_notice)
            self.crack_service.passwordFound.disconnect(self._show_crack_password)
            self.crack_service.targetsChanged.disconnect(self._save_crack_settings)
            self.crack_service.resultDirectoryRequested.disconnect(self._open_crack_result_directory)
        except (RuntimeError, TypeError):
            pass
