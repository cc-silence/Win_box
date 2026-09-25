"""Independent page assembly and task actions; no router runtime."""
from pathlib import Path
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout
from modules.config_manager import ConfigManager
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.main_pages.info_panel import InfoPanel
from modules.main_pages.packet_capture.capture_page_styles import CapturePageStyleManager
from modules.main_pages.packet_capture.crack.crack_page import CrackPage
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog


class CrackToolPage(QFrame):
    def __init__(self, service, parent=None, scale_manager=None, settings_manager=None, light_theme=True):
        super().__init__(parent)
        self.setObjectName("packetCapturePage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.crack_service = service
        self.scale_manager = scale_manager
        self.settings_manager = settings_manager or CaptureSettingsManager()
        self.settings = self.settings_manager.load()
        self._navigation_dirty = False
        self.light_theme = bool(light_theme)
        self.style_mgr = CapturePageStyleManager(self)
        self.root_layout = QHBoxLayout(self)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        saved_font_delta = int(ConfigManager().load().get("ui", "info_font_delta", fallback="0"))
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
        try:
            self.settings = self.settings_manager.save(self.settings)
        except OSError as exc:
            self.crack_info_panel.append_info(f"初始化配置失败：{exc}。请检查配置目录权限；当前选项尚未保存。", "error")
        self.crack_service.configure_state(self.settings_manager)
        self.crack_tab = CrackPage(
            self.crack_service,
            self.settings["crack"],
            self.crack_info_panel,
            self,
            settings_info_panel=self.crack_settings_info_panel,
            tools_info_panel=self.wordlist_info_panel,
        )
        self.crack_service.update_preferences(self.crack_tab.collect_settings())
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

        self.root_layout.addWidget(self.crack_tab)
        self.info_panels = (self.crack_info_panel, self.crack_settings_info_panel,
                            self.wordlist_info_panel)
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
        """只使用本软件上次导入位置；失效时回到下载目录，不再依赖路由器设置。"""
        from modules.config_manager import user_downloads_dir

        saved = self.settings.get("crack", {}).get(key, "")
        if saved:
            try:
                candidate = CaptureSettingsManager.resolve_path(saved)
                if candidate.is_dir():
                    return str(candidate)
            except (OSError, ValueError):
                pass
        downloads = user_downloads_dir()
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

    def _save_info_font_delta(self, delta):
        """沿用主页面共享的信息文字缩放配置。"""

        manager = ConfigManager()
        config = manager.load()
        config.set("ui", "info_font_delta", str(delta))
        try:
            manager.save(config)
        except OSError as exc:
            self.crack_info_panel.append_info(f"保存信息文字缩放失败：{exc}", "error")

    def set_light_theme(self, enabled, force=False):
        """应用主窗口主题；force 供主题文件整体切换时强制刷新。"""

        if not force and self.light_theme == bool(enabled):
            return
        self.style_mgr.set_light_theme(enabled)

    def _save_settings_with_feedback(self):
        try:
            self.settings["crack"]["wordlist_tools"] = self.crack_service.wordlist_tools.preferences
            self.settings = self.settings_manager.save(self.settings)
            self.crack_tab.settings = self.settings["crack"]
            self._navigation_dirty = False
            return True
        except OSError as exc:
            self.crack_info_panel.append_info(str(exc) + " / " + self.settings_manager.storage_hint(), "error")
            return False

    def apply_scale(self):
        for panel in self.info_panels:
            panel._scale_manager = self.scale_manager
        self.style_mgr.apply_scale()

    def has_background_activity(self):
        return self.crack_service.has_activity

    def dispose(self):
        if self._navigation_dirty:
            self.settings_manager.save_crack_navigation(self.settings["crack"]["last_tab"])
        self.crack_tab.dispose()
        connections = (
            (self.crack_service.messageGenerated, self.crack_info_panel.append_info),
            (self.crack_service.settingsMessageGenerated, self._append_crack_settings_info),
            (self.crack_service.presetsCompleted, self._show_presets_completed_notice),
            (self.crack_service.taskFinishedNotice, self._show_crack_result_notice),
            (self.crack_service.passwordFound, self._show_crack_password),
            (self.crack_service.targetsChanged, self._save_crack_settings),
            (self.crack_service.resultDirectoryRequested, self._open_crack_result_directory),
        )
        for signal, slot in connections:
            signal.disconnect(slot)
