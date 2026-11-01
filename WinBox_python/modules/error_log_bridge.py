"""把常驻业务错误信号接入公共日志，不依赖信息面板。"""
from modules.error_logs import record_message




def connect_download_errors(service):
    """下载失败和引擎错误统一保存，不记下载地址。"""
    from PySide6.QtCore import Qt
    service.engineError.connect(lambda text: record_message(text, source="download_engine"), Qt.DirectConnection)
    service.engineStartFailed.connect(lambda text: record_message(text, source="download_start"), Qt.DirectConnection)
    service.taskFailed.connect(lambda task: record_message(
        f"{task.software_name}: {task.error_message}", source="download"), Qt.DirectConnection)


def connect_update_errors(worker):
    """更新后台任务的终局失败直接落盘，成功不记。"""
    from PySide6.QtCore import Qt
    worker.finished.connect(lambda _sid, success, message, _path, _reasons:
                            None if success else record_message(message, source="update"), Qt.DirectConnection)
