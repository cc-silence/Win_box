"""First-run desktop shortcut consent; no desktop writes before acceptance."""
from PySide6.QtCore import QProcess, QTimer
from PySide6.QtWidgets import QLabel, QPushButton
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog, apply_common_dialog_theme
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.desktop_shell.application_identity import APP_DISPLAY_NAME
from modules.platform_services.windows_shortcuts import desktop_shortcut_command


def prepare_shortcut_prompt(manager):
    """Mark fresh configurations before automatic UI scale initialization."""
    config = manager.load()
    if not config.has_option("runtime", "desktop_shortcut_prompt") and not manager.has_saved_ui_scale():
        config.set("runtime", "desktop_shortcut_prompt", "pending")
        manager.save(config)


class ShortcutProgressDialog(FramelessDialog):
    def __init__(self, command, parent):
        super().__init__("创建桌面快捷方式", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.set_scaled_size((460, 220))
        self.error = ""
        self._settled = False
        self._cancelled = False
        self.command = command
        self.label = QLabel("正在创建桌面快捷方式…", self)
        self.content_layout.addWidget(self.label)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setObjectName("settingsSecondaryButton")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(self.cancel_button)
        self.process = QProcess(self)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.setInterval(15000)
        self.timeout.timeout.connect(self._timed_out)

    def exec(self):
        self.timeout.start()
        self.process.start(self.command[0], self.command[1:])
        # Windows can report FailedToStart synchronously inside start().
        # Do not reopen an already completed dialog.
        return self.result() if self._settled else super().exec()

    def _timed_out(self):
        self.error = "创建快捷方式超过 15 秒，请检查桌面目录权限。"
        self.reject()

    def reject(self):
        if self._settled:
            super().reject()
            return
        self._cancelled = True
        self.cancel_button.setEnabled(False)
        self.label.setText("正在停止创建快捷方式…")
        self.process.kill()

    def closeEvent(self, event):
        if not self._settled:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self.error = "无法启动快捷方式创建程序：" + self.process.errorString()
            self._finished(-1, QProcess.CrashExit)

    def _finished(self, exit_code, status):
        if self._settled:
            return
        self._settled = True
        self.timeout.stop()
        if exit_code != 0 and not self.error and not self._cancelled:
            self.error = f"快捷方式创建程序异常退出（代码 {exit_code}），请检查桌面目录及程序权限。"
        if self.error or self._cancelled or status != QProcess.NormalExit:
            super().reject()
        else:
            self.accept()


def offer_desktop_shortcut(window):
    manager = window.config_manager
    config = manager.load()
    if config.get("runtime", "desktop_shortcut_prompt", fallback="") != "pending":
        return
    question = ConfirmDialog(
        "创建桌面快捷方式", f"是否在桌面创建“{APP_DISPLAY_NAME}”快捷方式？",
        window, yes_text="创建", no_text="不创建")
    accepted = question.exec() == question.Accepted
    question.deleteLater()
    # Reload so a nested event loop cannot overwrite newer appearance choices.
    config = manager.load()
    config.set("runtime", "desktop_shortcut_prompt", "accepted" if accepted else "declined")
    try:
        manager.save(config)
    except OSError as exc:
        MessageDialog("首启设置保存失败", f"无法记住本次选择：{exc}。请检查配置目录权限。", window).exec()
        return
    if not accepted:
        return
    try:
        link, command, staging = desktop_shortcut_command(APP_DISPLAY_NAME)
        if link.exists():
            MessageDialog("桌面快捷方式", "桌面已有同名快捷方式，未覆盖原文件。", window).exec()
            return
        progress = ShortcutProgressDialog(command, window)
        try:
            result = progress.exec()
            error = progress.error
        finally:
            # The process has settled; cancellation may have bypassed PowerShell finally.
            staging.unlink(missing_ok=True)
            progress.deleteLater()
        if error:
            raise OSError(error)
        if result == progress.Accepted and not link.is_file():
            raise OSError(f"未找到创建后的快捷方式：{link}")
    except (OSError, ValueError) as exc:
        MessageDialog("创建快捷方式失败", f"{exc}。可以手动为程序创建桌面快捷方式。", window).exec()
