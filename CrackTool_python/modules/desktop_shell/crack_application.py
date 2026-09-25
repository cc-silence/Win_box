"""跑包工具应用外壳：独立身份、外观、托盘和受控退出。"""
import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import QApplication

from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.common_widgets.icon_button import create_themed_icon_button, refresh_tool_button_icons
from modules.config_manager import BASE_DIR, ConfigManager
from modules.dialog_theme import build_base_stylesheet
from modules.ui_scale_manager import UiScaleManager
from modules.desktop_shell.initial_ui_scale import initial_ui_scale
from modules.desktop_shell.initial_window_geometry import apply_initial_window_geometry, apply_scaled_window_geometry
from modules.desktop_shell.single_instance import SingleInstanceController
from modules.desktop_shell.tray_controller import TrayController
from modules.desktop_shell.window_theme import window_stylesheet
from modules.desktop_shell.application_icon import ICON_PATH, application_icon
from modules.desktop_shell.window_chrome import WindowChromeController
from modules.desktop_shell.application_identity import APP_DISPLAY_NAME, WINDOW_TITLE


class CrackWindow(FramelessDialog):
    """只承载跑包页面；后台服务由应用持有，隐藏窗口不会中断任务。"""

    appearanceChanged = Signal()

    def __init__(self, service, config_manager=None, smoke=False):
        self.config_manager = config_manager or ConfigManager()
        self.config = self.config_manager.load()
        scale = initial_ui_scale(self.config_manager, QApplication.primaryScreen(), persist=not smoke)
        self.config = self.config_manager.load()
        self.scale_manager = UiScaleManager(scale, self.config.get("ui", "font"))
        self.light_theme = self.config.get("ui", "theme") != "dark.qss"
        self.service = service
        self._exiting = False
        self._shutdown_requested = False
        self.tray = None
        super().__init__(APP_DISPLAY_NAME, inherit_parent_stylesheet=False)
        from modules.display_privacy import DisplayPrivacy
        self.display_privacy = DisplayPrivacy(service, self)
        self.title_label.setText(WINDOW_TITLE)
        self.setObjectName("crackToolWindow")
        self.setWindowIcon(application_icon())
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinMaxButtonsHint)
        self.scale_manager.publish(self)
        self.setMinimumSize(960, 600)
        self._dialog_position_prepared = True
        self.scale_manager.bind_layout(self.content_layout, margins=(12, 0, 8, 12), spacing=0)
        self.scale_manager.bind_layout(self.button_layout, margins=(0, 0, 0, 0), spacing=0)
        self.scale_manager.bind_metrics(self.title_bar, fixed_height=42)
        self.title_icon = QSvgWidget(str(ICON_PATH), self.title_bar)
        self.title_icon.setObjectName("crackToolTitleIcon")
        self.title_icon.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.scale_manager.bind_metrics(self.title_icon, fixed_size=(24, 24))
        self.scale_manager.bind_layout(self.title_bar_layout, margins=(14, 0, 8, 0), spacing=8)
        self.title_bar_layout.insertWidget(0, self.title_icon, 0, Qt.AlignVCenter)
        self.scale_manager.bind_metrics(self.close_btn, fixed_size=(32, 32), icon_size=20)
        self.privacy_button = self._title_button("cil-lock-unlocked.png", "隐私模式：关闭，点击隐藏信号名称和 MAC", self._toggle_privacy)
        self.privacy_button.setCheckable(True)
        self.privacy_button.setAccessibleName("隐私模式")
        self.display_privacy.toggled.connect(self._refresh_privacy_button)
        self.theme_button = self._title_button("cil-sun.png", "切换深浅主题", self.toggle_theme)
        self.minimize_button = self._title_button("icon_minimize.png", "最小化", self.showMinimized)
        self.maximize_button = self._title_button("icon_maximize.png", "最大化／还原", self.toggle_maximized)
        self.window_chrome = WindowChromeController(self)
        self._apply_outer_appearance()
        from modules.main_pages.crack_tool_page import CrackToolPage
        self.page = CrackToolPage(service, self, self.scale_manager, light_theme=self.light_theme)
        self.content_layout.addWidget(self.page)
        self.service.completion_action.set_window_owner(self)
        self.service.activityChanged.connect(self._finish_exit_if_idle)
        self.apply_appearance()
        apply_initial_window_geometry(self)

    def _toggle_privacy(self):
        self.display_privacy.set_enabled(not self.display_privacy.enabled)

    def _refresh_privacy_button(self, enabled):
        from PySide6.QtCore import QSignalBlocker
        from modules.icon_utils import get_theme_icon
        name = "cil-lock-locked.png" if enabled else "cil-lock-unlocked.png"
        path = str(BASE_DIR / "images/icons" / name)
        with QSignalBlocker(self.privacy_button):
            self.privacy_button.setChecked(enabled)
        self.privacy_button.setProperty("iconPath", path)
        self.privacy_button.setIcon(get_theme_icon(path, self.light_theme))
        self.privacy_button.setToolTip("隐私模式：已开启，点击恢复显示" if enabled else "隐私模式：关闭，点击隐藏信号名称和 MAC")

    def _title_button(self, icon, tooltip, callback):
        button = create_themed_icon_button(self.title_button_box, str(BASE_DIR / "images/icons" / icon), tooltip)
        button.setObjectName("windowTitleButton")
        self.scale_manager.bind_metrics(button, fixed_size=(32, 32), icon_size=20)
        self.title_button_box_layout.insertWidget(self.title_button_box_layout.count() - 1, button)
        button.clicked.connect(callback)
        return button

    def _apply_outer_appearance(self):
        scale = self.scale_manager
        scale.publish(self)
        font = QFont(scale._resolved_font(), scale.font_pt())
        font.setBold(scale.font_family == "bold")
        self.setFont(font)
        self._winbox_dialog_stylesheet = build_base_stylesheet(self.config_manager, self.light_theme,
            "light.qss" if self.light_theme else "dark.qss", scale)
        self.setStyleSheet(window_stylesheet(self.config_manager, self.light_theme, scale))
        scale.register_layout_tree(self)
        scale.apply_bound_metrics(self)
        self.update_resize_grips()
        refresh_tool_button_icons(self, self.light_theme)

    def apply_appearance(self):
        """显式刷新外观；不使用轮询，也不重建运行中的页面。"""
        self._apply_outer_appearance()
        self.page.scale_manager = self.scale_manager
        self.page.set_light_theme(self.light_theme, force=True)
        self.page.apply_scale()
        self.appearanceChanged.emit()

    def set_appearance(self, scale, font, close_action):
        """先保存后应用；失败保留原外观，由表单回显旧值。"""
        config = self.config_manager.load()
        config.set("ui", "scale", str(UiScaleManager.clamp_global_scale(scale)))
        config.set("ui", "font", str(font))
        config.set("runtime", "close_button_action", close_action)
        try:
            self.config_manager.save(config)
        except OSError as exc:
            MessageDialog("保存失败", f"无法保存界面设置：{exc}。请检查配置目录权限和磁盘空间。", self).exec()
            return False
        previous_geometry = self.geometry()
        previous_scale = self.scale_manager.global_scale
        self.config = config
        self.scale_manager = UiScaleManager(scale, font)
        self.apply_appearance()
        apply_scaled_window_geometry(self, previous_geometry, previous_scale)
        return True

    def toggle_theme(self):
        config = self.config_manager.load()
        config.set("ui", "theme", "dark.qss" if self.light_theme else "light.qss")
        try:
            self.config_manager.save(config)
        except OSError as exc:
            MessageDialog("保存失败", f"无法保存主题：{exc}。请检查配置目录。", self).exec()
            return
        self.config = config
        self.light_theme = not self.light_theme
        self.apply_appearance()

    def toggle_maximized(self):
        self.window_chrome.toggle_maximized()

    def restore_window(self):
        """托盘和第二次启动只恢复本软件，不激活 WinBox。"""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def reject(self):
        self.close()

    def keyPressEvent(self, event):
        # 主窗口只借用弹窗外壳，不继承回车自动提交或 Esc 关闭语义。
        # 子控件先处理自己的编辑/激活按键，仅拦截传播到主窗口的剩余事件。
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            event.accept()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        if self._exiting:
            event.accept()
            return
        event.ignore()
        if self._shutdown_requested:
            return
        action = self.config_manager.load().get("runtime", "close_button_action", fallback="ask")
        if action == "ask" and self.tray is not None and self.tray.available:
            choice = {"value": None}
            dialog = ConfirmDialog("关闭" + APP_DISPLAY_NAME, "退出软件，还是留在托盘继续任务？", self,
                                   yes_text="退出软件", no_text="留在托盘")
            dialog.yes_button.clicked.connect(lambda: choice.update(value="exit"))
            dialog.no_button.clicked.connect(lambda: choice.update(value="tray"))
            dialog.exec()
            action = choice["value"]
            if action is None:
                return
        if action == "tray" and self.tray is not None and self.tray.available:
            self.hide()
        else:
            self.request_exit()

    def request_exit(self):
        """实际退出先确认，异步等待全部任务槽清理完成，不在界面线程等待。"""
        if self._shutdown_requested:
            return
        if self.service.has_activity:
            dialog = ConfirmDialog("退出" + APP_DISPLAY_NAME, "任务仍在运行。退出会停止任务，并保留已有可恢复进度。是否退出？", self)
            if dialog.exec() != dialog.Accepted:
                return
        if not self.page._save_settings_with_feedback():
            return
        self._shutdown_requested = True
        self.page.setEnabled(False)
        self.service.shutdown()
        self._finish_exit_if_idle()

    def _finish_exit_if_idle(self):
        if not self._shutdown_requested or self.service.has_activity or self._exiting:
            return
        self._exiting = True
        self.page.dispose()
        if self.tray is not None:
            self.tray.close()
        self.close()
        QApplication.instance().quit()


def run():
    """初始化独立应用；烟测使用临时配置，不连接路由器或运行真实计算。"""
    smoke = "--smoke-test" in sys.argv
    temporary = None
    if smoke:
        temporary = tempfile.TemporaryDirectory(prefix="cracktool-smoke-")
        os.environ["CRACKTOOL_USER_CONFIG_DIR"] = str(Path(temporary.name) / "user")
        from modules import config_manager
        config_manager.CONFIG_DIR = Path(temporary.name) / "mirror"
        config_manager.SETTINGS_FILE = config_manager.CONFIG_DIR / "settings.ini"
        if os.environ.get("QT_QPA_PLATFORM") is None:
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CrackTool.Desktop")
    app = QApplication(sys.argv)
    app.setApplicationName("CrackTool")
    app.setApplicationDisplayName(APP_DISPLAY_NAME)
    app.setOrganizationName("CrackTool")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(application_icon())
    from modules.common_widgets.input_appearance import install_input_appearance
    from modules.common_widgets.tooltip_policy import install_tooltip_policy
    from modules.common_widgets.path_drop import install_path_drop_support
    from modules.interaction_guards import install_interaction_guards
    install_input_appearance(app)
    install_tooltip_policy(app)
    install_path_drop_support(app)
    install_interaction_guards(app)
    from modules.crack_services.crack_service import CrackService
    service = CrackService(app)
    instance = None
    owner = {}
    if not smoke:
        instance = SingleInstanceController(lambda: owner["window"].restore_window(), app)
        if not instance.acquire():
            return 0
        app.aboutToQuit.connect(instance.close)
    startup_config = ConfigManager()
    if not smoke:
        from modules.desktop_shell.first_run_shortcut import prepare_shortcut_prompt
        try:
            prepare_shortcut_prompt(startup_config)
        except OSError as exc:
            import logging
            logging.getLogger(__name__).warning("Cannot save first-run shortcut preference: %s", exc)
    window = CrackWindow(service, config_manager=startup_config, smoke=smoke)
    owner["window"] = window
    if smoke:
        window.show()
        for index in range(window.page.crack_tab.tabs.count()):
            window.page.crack_tab.tabs.setCurrentIndex(index)
            app.processEvents()
        _smoke_chrome(window, app)
        if "--smoke-test-worker" in sys.argv:
            _smoke_worker(Path(temporary.name))
        window.page.dispose()
        service.shutdown()
        print("CRACKTOOL_SMOKE_OK: five pages loaded", flush=True)
        window._exiting = True
        window.close()
        if temporary is not None:
            temporary.cleanup()
        return 0
    window.tray = TrayController(app.windowIcon(), window.restore_window, window.request_exit, app)
    window.show()
    from modules.desktop_shell.first_run_shortcut import offer_desktop_shortcut
    offer_desktop_shortcut(window)
    return app.exec()


def _smoke_chrome(window, app):
    """Exercise real frozen resource paths and chrome metrics using smoke-only config."""
    for light in (True, False):
        window.light_theme = light
        for level in UiScaleManager.GLOBAL_LEVELS:
            if not window.set_appearance(level, "default", "ask"):
                raise RuntimeError("Smoke appearance update failed")
            window.showNormal()
            app.processEvents()
            for button in (window.theme_button, window.minimize_button,
                           window.maximize_button, window.close_btn):
                size = button.iconSize()
                if size.width() != window.scale_manager.px(20) or button.icon().pixmap(size).size() != size:
                    raise RuntimeError("Frozen title icon did not scale")
            if window.top_left_grip.width() != window.scale_manager.px(16):
                raise RuntimeError("Frozen resize hit region did not scale")
            for grip in window._all_grips():
                if grip.geometry().intersected(window.window_frame.geometry()).isEmpty():
                    raise RuntimeError("Frozen resize hit region misses the visible frame")
    print("CRACKTOOL_CHROME_SMOKE_OK: four scales, two themes", flush=True)


def _smoke_worker(root):
    """用固定小字典验证冻结子进程和 CPU 内核，不读取用户包或字典。"""
    from modules.crack_services.wordlist_operations import WordlistRequest
    from modules.crack_services.wordlist_process import ProcessCancellation, run_isolated
    source = root / "input.txt"
    source.write_bytes(b"short\nabcdefgh\nabcdefgh\n")
    request = WordlistRequest("filter", (str(source),), str(root / "filtered"),
                              filter_length=True, save_removed=True, timeout_seconds=20)
    result = run_isolated(request, ProcessCancellation(), lambda payload: None)
    if result["output_lines"] != 2 or result["filtered_lines"] != 1:
        raise RuntimeError("Frozen dictionary worker returned invalid counts")
    import hashlib
    import hmac
    from modules.crack_services.hashcat_runner import HashcatPlan
    from modules.crack_services.native_cpu_runner import NativeCpuRunner
    ssid, ap, sta = b"CrackTool-fixture", bytes.fromhex("021122334455"), bytes.fromhex("0266778899aa")
    key = hashlib.pbkdf2_hmac("sha1", b"abcdefgh", ssid, 4096, 32)
    digest = hmac.new(key, b"PMK Name" + ap + sta, hashlib.sha1).digest()[:16]
    record = root / "synthetic.22000"
    record.write_text(f"WPA*01*{digest.hex()}*{ap.hex()}*{sta.hex()}*{ssid.hex()}***\n", encoding="ascii")
    plan = HashcatPlan(hash_file=str(record), dictionaries=(str(source),), cpu_only=True,
                       cpu_threads=1, session_dir=root / "cpu-session")
    cpu = NativeCpuRunner(plan, lambda payload: None, lambda text, level: None).run()
    if not cpu.get("password") and not cpu.get("cracked"):
        raise RuntimeError("Frozen CPU fixture did not produce a match")
