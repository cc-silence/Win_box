"""WinBox 常驻运行时：托盘和常驻功能长期存在，完整主窗口按需创建。"""

import gc

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtGui import QIcon, QPixmapCache
from PySide6.QtWidgets import QApplication

from modules.config_manager import BASE_DIR, ConfigManager
from modules.desktop_shell.startup_firewall_controller import StartupFirewallController
from modules.desktop_shell.tray_controller import TrayController
from modules.platform_services.windows_autostart import set_enabled as set_autostart_enabled
from modules.platform_services.windows_global_hotkey import WindowsGlobalHotkey


class ResidentFeature:
    """未来闹钟、鼠标手势等常驻功能的生命周期约定。"""
    key = ""
    def enabled(self, config): raise NotImplementedError
    def start(self, runtime): raise NotImplementedError
    def stop(self): raise NotImplementedError
    def is_busy(self): return False


class QuickLauncherFeature(ResidentFeature):
    """快捷命令的热键与顶层窗口所有者。"""
    key = "quick_launcher"
    def __init__(self): self.runtime = self.hotkey = self.dialog = None
    def enabled(self, config): return ConfigManager.bool_value(config.get("launcher", "resident_enabled", fallback="true"))
    def start(self, runtime):
        self.runtime = runtime
        if self.hotkey is None: self.hotkey = WindowsGlobalHotkey(self.toggle)
        if ConfigManager.bool_value(runtime.config.get("launcher", "hotkey_enabled", fallback="true")):
            self.hotkey.register(runtime.config.get("launcher", "hotkey", fallback="Alt+Shift+F"))
        else:
            self.hotkey.unregister()
    def stop(self):
        if self.hotkey: self.hotkey.unregister()
        if self.dialog:
            self.dialog.close_for_application_exit(); self.dialog.deleteLater(); self.dialog = None
        self.runtime = None
    def ensure_dialog(self):
        if self.runtime and self.dialog is None:
            # 快捷窗口的网格、系统图标提供器和动画类仅在首次按热键时才加载。
            from modules.quick_launcher.quick_launcher_dialog import QuickLauncherDialog
            self.dialog = QuickLauncherDialog(self.runtime)
            self.dialog.apply_theme(self.runtime.theme_name)
        return self.dialog
    def toggle(self):
        dialog = self.ensure_dialog()
        if dialog: dialog.toggle_visibility()


class ResidentRuntime(QObject):
    """管理常驻功能、后台服务和可释放的 MainWindow。"""
    def __init__(self, main_window_factory, parent=None):
        super().__init__(parent)
        self._main_window_factory = main_window_factory
        self.main_window = None
        self._exiting = False
        self._background_mode = False
        self._tray_resident_requested = False
        self.config_manager = ConfigManager(); self.config = self.config_manager.load()
        self.theme_name = self.config.get("ui", "theme", fallback=self.config_manager.DEFAULT_THEME_LABEL)
        # 下载和版本检测只服务完整主界面；纯快捷命令后台模式不应为它们加载对象和缓存。
        self._download_service = None
        self._version_checker = None
        # 抓包页面可以被待机释放，但抓包会话必须继续存在，因此服务由运行时按需持有。
        self._capture_service = None
        from modules.display_privacy import DisplayPrivacy
        self.display_privacy = DisplayPrivacy(self)
        self._log_export_service = None
        from modules.cache_maintenance import CacheMaintenance
        self.cache_maintenance = CacheMaintenance(self)
        self.cache_maintenance.activityChanged.connect(self._cache_activity_changed)
        self._cache_startup_started = False
        self._cache_exit_started = False
        # 防火墙审计属于进程级后台任务，不应由会被待机释放的 MainWindow 持有。
        self._startup_firewall_controller = StartupFirewallController(self)
        self._startup_firewall_controller.activity_changed.connect(self.notify_activity_changed)
        from modules.desktop_shell.startup_firewall_presenter import StartupFirewallPresenter
        self._startup_firewall_presenter = StartupFirewallPresenter(self._startup_firewall_controller, self)
        self._timer = QTimer(self); self._timer.setSingleShot(True); self._timer.timeout.connect(self._dispose_if_idle)
        self._features = [QuickLauncherFeature()]
        icon = next((p for p in (BASE_DIR / "resources" / "icon.ico", BASE_DIR / "_internal" / "icon.ico", BASE_DIR / "icon.ico") if p.is_file()), BASE_DIR / "icon.ico")
        self.tray_controller = TrayController(QIcon(str(icon)), self.show_main_window, self.exit_application, self)
        if self.tray_controller.available: QApplication.instance().setQuitOnLastWindowClosed(False)
    @property
    def download_service(self):
        """按需创建下载服务；首次打开主窗口或下载时才构造 aria2 调度对象。"""
        if self._download_service is None:
            from modules.download_services.aria2_downloader import Aria2Downloader
            from modules.config_manager import DownloadConfigManager
            self._download_service = Aria2Downloader(DownloadConfigManager(), self)
            from modules.error_log_bridge import connect_download_errors
            connect_download_errors(self._download_service)
            self._download_service.activityChanged.connect(self.notify_activity_changed)
        return self._download_service
    @property
    def version_checker(self):
        """按需创建版本检测服务，避免后台快捷命令模式加载脚本检测链。"""
        if self._version_checker is None:
            from modules.version_services.version_checker import VersionChecker
            self._version_checker = VersionChecker(self.config_manager, self)
            self._version_checker.activityChanged.connect(self.notify_activity_changed)
        return self._version_checker
    @property
    def capture_service(self):
        """按需创建抓包常驻服务，页面销毁或托盘隐藏不会结束抓包会话。"""
        if self._capture_service is None:
            from modules.capture_services.capture_service import CaptureService
            self._capture_service = CaptureService(self)
            from modules.error_log_bridge import connect_capture_errors
            connect_capture_errors(self._capture_service)
            self._capture_service.network_ready = self._startup_firewall_controller.wait_ready
            self._capture_service.activityChanged.connect(self.notify_activity_changed)
            self._capture_service.openwrtSnapshotChanged.connect(self.display_privacy.register_snapshot)
            self._capture_service.router_signals.snapshotChanged.connect(self.display_privacy.register_snapshot)
            self.display_privacy.register_snapshot(self._capture_service.openwrt_snapshot)
            self.display_privacy.register_snapshot(self._capture_service.router_signals.snapshot)
        return self._capture_service
    @property
    def log_export_service(self):
        if self._log_export_service is None:
            from modules.log_services import LogExportService
            self._log_export_service = LogExportService(self)
            self._log_export_service.activityChanged.connect(self._log_export_activity_changed)
        return self._log_export_service

    def _log_export_activity_changed(self):
        if self._exiting:
            self._finish_exit()
        else:
            self.notify_activity_changed()

    def start(self, background=False):
        if not self._cache_startup_started:
            from .startup_cache_cleanup import cleanup_startup_caches, startup_cache_roots
            self._cache_startup_started = True
            update_root = startup_cache_roots()
            self.cache_maintenance.start(lambda cancel: cleanup_startup_caches(
                cancel, self.cache_maintenance.warning.emit, update_root))
        self._background_mode = background; self.apply_settings()
        if background and not self.has_features(): self.exit_application()
        elif not background: self.show_main_window()

    def _cache_activity_changed(self):
        """维护结束后继续退出事务，否则重算常驻活动。"""
        if self._exiting:
            self._finish_exit()
        else:
            self.notify_activity_changed()

    def start_startup_firewall_audit(self):
        """启动一次联网组件防火墙审计。

        返回值：True 表示本次开始后台审计，False 表示本进程已执行或仍在执行。
        副作用：可能创建持久防火墙规则；活动状态会自动参与主窗口待机释放判断。
        调用限制：完整主窗口在首帧稳定后调用，后台模式可在运行时启动后立即调用。
        """
        return self._startup_firewall_controller.start()

    def connect_startup_firewall_failure(self, callback):
        """连接防火墙审计失败回调。

        参数：callback 接收用户可读错误文本。
        返回值：无。
        副作用：连接 Qt 信号；回调在主线程执行，适合转交给界面反馈通道。
        """
        if callable(callback):
            self._startup_firewall_controller.failed.connect(callback)
    def apply_settings(self):
        self.config = self.config_manager.load(); self.theme_name = self.config.get("ui", "theme", fallback=self.theme_name)
        for feature in self._features:
            running = getattr(feature, "runtime", None) is self
            if feature.enabled(self.config) and not running: feature.start(self)
            elif not feature.enabled(self.config) and running: feature.stop()
        set_autostart_enabled(ConfigManager.bool_value(self.config.get("runtime", "run_at_login", fallback="false")) and self.has_features())
        if not self._memory_optimization_enabled():
            self._timer.stop()
        else:
            self.notify_activity_finished()
        if not self.has_features() and self.main_window is not None and not self.main_window.isVisible(): self.exit_application()
    def has_features(self): return any(getattr(feature, "runtime", None) is self for feature in self._features)
    def quick_feature(self): return self._features[0]
    def toggle_quick_launcher(self):
        if self.has_features(): self.quick_feature().toggle()
    def refresh_quick_launcher(self):
        if self.quick_feature().dialog: self.quick_feature().dialog.reload_items()

    def release_network_download_services(self):
        """释放只服务联网下载页面的后台对象。

        返回值：无活跃下载和版本检测时返回 True；仍有运行任务时返回 False。
        副作用：停止 aria2 服务并销毁下载器、版本检测器实例；下次普通模式需要时会按需重建。
        """
        if self._download_service is not None and self._download_service.active_tasks:
            return False
        if self._version_checker is not None and self._version_checker.is_busy:
            return False
        if self._download_service is not None:
            self._download_service.stop()
            self._download_service.deleteLater()
            self._download_service = None
        if self._version_checker is not None:
            self._version_checker.deleteLater()
            self._version_checker = None
        return True
    def apply_quick_launcher_theme(self, theme_name):
        """同步快捷命令窗口主题，并保存供后续延迟创建窗口使用。

        参数：theme_name 是主窗口当前主题名称。
        返回值：无。
        副作用：已创建的快捷命令窗口会立即重新应用 QSS；未创建时仅保存主题名称。
        调用限制：主题预览和主窗口标题栏切换都必须经由此方法，不能只更新 MainWindow 字段。
        """
        self.theme_name = theme_name
        dialog = self.quick_feature().dialog
        if dialog is not None:
            dialog.apply_theme(theme_name)
    def apply_launcher_hotkey(self, text):
        """按最新配置应用快捷命令热键；开关关闭时注销热键不再拦截按键。

        参数：text 是设置页保存的一组快捷键。
        返回值：无。
        副作用：开关开启时注册 Windows 全局热键，关闭时释放已注册热键。
        调用限制：设置页保存后经 launcherHotkeyChanged 触发；此处重读磁盘配置，
        保证开关状态与刚保存的一致，不依赖可能滞后的内存配置。
        """
        if not self.has_features():
            return
        self.config = self.config_manager.load()
        if ConfigManager.bool_value(self.config.get("launcher", "hotkey_enabled", fallback="true")):
            self.quick_feature().hotkey.register(text)
        else:
            self.quick_feature().hotkey.unregister()
    def attach_main_window(self, window):
        """登记当前主窗口并保持常驻运行时关联。"""
        self._timer.stop()
        self.main_window = window
    def show_main_window(self):
        if self._exiting: return
        self._timer.stop()
        if self.main_window is None: self.main_window = self._main_window_factory()
        self._background_mode = False
        if self.main_window.isMinimized():
            self.main_window.setWindowState(self.main_window.windowState() & ~Qt.WindowMinimized)
        self.main_window.show(); self.main_window.raise_(); self.main_window.activateWindow()
        self._startup_firewall_presenter.show_for(self.main_window)
        if getattr(self, "app_updates", None) is not None and self._startup_firewall_presenter.done:
            self.app_updates.window_ready()
    def request_hide_main_window(self, window):
        if window is not self.main_window or self._exiting: return
        if not self.tray_controller.available:
            window.showMinimized()
            return
        self._tray_resident_requested = True
        window.hide()
        # 用户主动选择托盘时独立常驻，不依赖快捷命令功能是否开启。
        self.notify_activity_finished()
    def notify_activity_finished(self):
        if not self._memory_optimization_enabled():
            self._timer.stop()
            return
        if self.main_window is None:
            self._timer.stop()
            return
        if self.main_window.isVisible():
            self._timer.stop()
            return
        capture_busy = bool(self._capture_service is not None and
                            (self._capture_service.is_busy or self._capture_service.router_terminal.active))
        if not self.has_features() and not capture_busy and not getattr(self, "_tray_resident_requested", False):
            # 抓包是唯一临时后台活动时，任务结束后应恢复“无常驻功能则退出”的约定，
            # 不能留下用户无法从任务状态理解的空托盘进程。
            self.exit_application()
            return
        blockers = self.idle_blockers()
        if blockers:
            self._timer.stop()
            return
        delay_ms = self._standby_cleanup_milliseconds()
        self._timer.start(delay_ms)
    def notify_activity_changed(self):
        """在任一后台活动状态变化后，安全地重评估待机释放条件。

        返回值：无。
        副作用：立即取消旧待机计时，并在当前 Qt 事件处理完成后重新判断是否可开始新的
        空闲倒计时。这样任务开始信号可先于内部状态写入，任务结束信号也不会遗漏。
        调用限制：后台服务只能发出“状态变化”通知，不能直接销毁 MainWindow。
        """
        if self._exiting:
            return
        self._timer.stop()
        QTimer.singleShot(0, self.notify_activity_finished)
    def _standby_cleanup_milliseconds(self):
        """返回主窗口隐藏后释放页面前的空闲等待时间。

        返回值：安全限制后的毫秒数，配置损坏或缺失时使用 30 秒默认值。
        副作用：无，只读取当前已加载的运行时配置。
        调用限制：等待时间不允许低于 5 秒或高于 1 小时，避免错误配置导致频繁重建页面或
        长期无法释放内存。
        """
        try:
            seconds = int(self.config.get("runtime", "standby_cleanup_seconds", fallback="30"))
        except (TypeError, ValueError):
            seconds = 30
        return max(5, min(seconds, 3600)) * 1000
    def _memory_optimization_enabled(self):
        """返回是否允许托盘空闲后销毁主窗口；关闭时只隐藏窗口，不释放页面。"""
        return ConfigManager.bool_value(self.config.get("runtime", "auto_optimize_memory", fallback="true"))
    def is_busy(self):
        return bool(self.idle_blockers())

    def idle_blockers(self):
        """返回当前阻止主窗口页面释放的后台活动说明。

        返回值：字符串列表；空列表表示当前没有阻塞项。
        副作用：无，只读取运行时和主窗口内存状态。
        调用限制：暂停下载不在这里出现，因为暂停任务可由 aria2 与状态文件独立保存，
        不应阻止主页面释放。
        """
        blockers = []
        if self._log_export_service is not None and self._log_export_service.active:
            blockers.append("\u65e5\u5fd7\u5bfc\u51fa\u4ecd\u5728\u8fd0\u884c")
        if self.cache_maintenance.active:
            blockers.append("缓存维护仍在运行")
        if self._download_service is not None:
            tasks = self._download_service.main_window_blocking_tasks
            if tasks:
                blockers.append(f"下载任务 {len(tasks)} 个")
            if self._download_service.is_starting:
                blockers.append("下载引擎正在启动")
        if self._version_checker is not None and self._version_checker.is_busy:
            blockers.append("版本检测仍在运行")
        updates = getattr(self, "app_updates", None)
        if updates is not None and (updates.active or updates.dialog is not None):
            blockers.append("\u6b63\u5728\u68c0\u67e5 WinBox \u66f4\u65b0\u6216\u663e\u793a\u66f4\u65b0\u63d0\u793a")
        if self._startup_firewall_controller.active:
            blockers.append("启动防火墙审计仍在运行")
        if self._capture_service is not None and self._capture_service.is_busy:
            blockers.append("抓包任务或环境检测仍在运行")
        if self._capture_service is not None and self._capture_service.router_terminal.active:
            blockers.append("路由器终端会话仍在运行")
        if self.main_window is not None:
            detailed = getattr(self.main_window, "memory_cleanup_blockers", None)
            if callable(detailed):
                blockers.extend(detailed())
            elif self.main_window.has_background_activity():
                blockers.append("主窗口后台活动仍在运行")
        for feature in self._features:
            if feature.is_busy():
                blockers.append(f"常驻功能 {feature.key or type(feature).__name__} 正在运行")
        return blockers
    def _dispose_if_idle(self):
        if self.main_window is None or self.main_window.isVisible() or self.is_busy():
            return
        window = self.main_window; self.main_window = None; window.prepare_for_runtime_dispose(); window.deleteLater()
        # 等 Qt 处理 deleteLater 后再清理缓存，避免主窗口子控件仍暂时持有图片引用。
        QTimer.singleShot(0, self._release_standby_caches)
    def _release_standby_caches(self):
        """释放只服务完整主界面的图标和图片缓存。

        快捷命令窗口本身仍持有正在显示的图标，因此不会受影响；这里只清理 Qt 全局缓存
        和主题图标模块中的可再生成缓存，降低浏览过多个页面后的待机基线。
        """
        from modules.icon_utils import clear_icon_cache
        QPixmapCache.clear()
        clear_icon_cache()
        if self._version_checker is not None:
            self._version_checker.invalidate_cache()
        dialog = self.quick_feature().dialog
        if dialog is not None:
            dialog.file_icon_provider.clear_cache()
        gc.collect()

    def exit_application(self):
        if self._exiting: return
        self._exiting = True; self._timer.stop()
        if getattr(self, "app_updates", None) is not None:
            self.app_updates.stop()
        for feature in self._features: feature.stop()
        cleaner = getattr(self.main_window, "cleanup_feature", None)
        if cleaner is not None:
            cleaner.shutdown(self._finish_exit)
        if self._log_export_service is not None:
            self._log_export_service.cancel()
        if self._download_service is not None:
            self._download_service.stop()
        if self._capture_service is not None:
            self._capture_service.activityChanged.connect(self._finish_exit)
            self._capture_service.shutdown()
        self._finish_exit()

    def _finish_exit(self):
        """抓包任务完成取消清理后再结束事件循环。"""
        if getattr(self, "app_updates", None) is not None and self.app_updates.active:
            self._app_update_exit_waiting = True
            return
        cleaner = getattr(self.main_window, "cleanup_feature", None)
        if cleaner is not None and cleaner.active:
            return
        if self._log_export_service is not None and self._log_export_service.active:
            return
        if self.cache_maintenance.active:
            return
        if self._capture_service is not None and self._capture_service.is_busy:
            return
        if not self._cache_exit_started:
            from modules.capture_services.local_cache_cleanup import capture_cache_roots, cleanup_capture_caches
            self._cache_exit_started = True
            roots = capture_cache_roots()
            self.cache_maintenance.start(lambda cancel: cleanup_capture_caches(
                roots, cancel, self.cache_maintenance.warning.emit))
            return
        self.tray_controller.close()
        if self.main_window: self.main_window.prepare_for_runtime_dispose(); self.main_window.deleteLater(); self.main_window = None
        QApplication.instance().quit()
