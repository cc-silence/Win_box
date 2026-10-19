"""设置页错误日志导出交互，复用常驻导出任务。"""
from datetime import datetime
from PySide6.QtCore import QObject

from modules.config_manager import user_downloads_dir


class ErrorLogController(QObject):
    """文件选择留在主线程，读取和压缩交给后台。"""
    def __init__(self, window, button):
        super().__init__(window)
        self.window, self.button = window, button
        self.service = None
        button.clicked.connect(self.export)

    def export(self):
        """导出持久日志，取消选择不执行磁盘任务。"""
        from modules.error_log_export import export_error_logs
        from modules.log_services import LogExportService
        owner = self.window.parentWidget() or self.window
        runtime = getattr(owner, "runtime", None)
        if runtime is not None:
            if runtime._exiting:
                return
            service = runtime.log_export_service
        else:
            service = getattr(owner, "log_export_service", None)
            if service is None:
                service = LogExportService(owner)
                owner.log_export_service = service
        if service.active:
            self._show("已有日志正在导出，请等待完成。")
            return
        picked, _ = self.window._get_save_file_name(
            self.window, "导出错误日志",
            str(user_downloads_dir() / f"WinBox_errors_{datetime.now():%Y%m%d_%H%M%S}.zip"), "ZIP (*.zip)")
        if not picked:
            return
        self.service = service
        service.completed.connect(self._completed)
        service.failed.connect(self._failed)
        service.activityChanged.connect(self._activity_changed)
        self.button.setEnabled(False)
        if not service.start(export_operation=export_error_logs, destination=picked):
            self._disconnect()
            self._show("另一个导出任务已启动，请稍后重试。")

    def _show(self, message):
        owner = self.window.parentWidget() or self.window
        if (getattr(getattr(owner, "runtime", None), "_exiting", False)
                or getattr(owner, "_export_close_pending", False)):
            return
        self.window._show_message_dialog(self.window, "导出错误日志", message)

    def _completed(self, result):
        if getattr(getattr(self.window.parentWidget(), "runtime", None), "_exiting", False):
            return
        message = f"已导出 {result['diagnostics_included']} 个错误日志文件：\n{result['zip_path']}"
        if result["skipped"]:
            message += "\n部分文件未收录，原因见压缩包内 manifest.json。"
        self._show(message)

    def _failed(self, detail):
        self._show("导出未完成：" + detail)

    def _activity_changed(self):
        if self.service is not None and not self.service.active:
            self._disconnect()

    def _disconnect(self):
        if self.service is not None:
            self.service.completed.disconnect(self._completed)
            self.service.failed.disconnect(self._failed)
            self.service.activityChanged.disconnect(self._activity_changed)
            self.service = None
        self.button.setEnabled(True)
