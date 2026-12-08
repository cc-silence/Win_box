"""更新目录扫描 worker：只接收独立数据，不持有页面或配置管理器。"""
from dataclasses import dataclass
import logging
import time

from PySide6.QtCore import QThread, Signal

from modules.update_services.update_package_scanner import UpdatePackageScanner
from modules.update_services.update_scan_input import UpdateScanCancelled, UpdateScanTimedOut


@dataclass
class UpdatePackageScanResult:
    """一次扫描的记录和提示；只在线程退出后交给主线程使用。"""
    records: list
    default_position: str
    invalid_download_locations: list
    skipped_incomplete_downloads: list
    skipped_unverified_windows_packages: list
    external_windows_packages: list


@dataclass
class UpdatePackageScanOutcome:
    """工作线程的单次结果；取消不作为用户错误，失败不会替换当前列表。"""
    result: UpdatePackageScanResult | None = None
    error: str = ''
    cancelled: bool = False


class UpdatePackageScanWorker(QThread):
    """线性扫描任务，只有 run 在后台执行；不运行事件循环、不操作任何界面。

    线程对象归主线程 controller 所有；run 仅访问输入、Event 和局部 scanner。
    无需 moveToThread，启动失败也能在所属主线程直接安排对象释放。
    """
    completed = Signal(object)

    def __init__(self, scan_input, cancel_event, timeout_seconds=30.0):
        super().__init__()
        self._input = scan_input
        self._cancel_event = cancel_event
        self._timeout_seconds = timeout_seconds
        self._deadline = None

    def _checkpoint(self):
        """检查取消和期限；不能抢占正在阻塞的单次文件或清单读取操作。"""
        if self._cancel_event.is_set():
            raise UpdateScanCancelled()
        if time.monotonic() >= self._deadline:
            raise UpdateScanTimedOut()

    def run(self):
        """使用全新扫描器，发送结果后完成收尾；调用方仍须等 thread.finished。"""
        self._deadline = time.monotonic() + self._timeout_seconds
        try:
            self._checkpoint()
            scanner = UpdatePackageScanner(scan_input=self._input)
            records = scanner.scan(cancel_check=self._checkpoint)
            self._checkpoint()
            outcome = UpdatePackageScanOutcome(result=UpdatePackageScanResult(
                records, self._input.default_position,
                list(scanner.invalid_download_locations),
                list(scanner.skipped_incomplete_downloads),
                list(scanner.skipped_unverified_windows_packages),
                list(scanner.external_windows_packages),
            ))
        except UpdateScanCancelled:
            outcome = UpdatePackageScanOutcome(cancelled=True)
        except UpdateScanTimedOut:
            outcome = UpdatePackageScanOutcome(error='扫描更新包超时，请检查下载目录是否可访问后重试。')
        except Exception as exc:
            logging.getLogger('winbox.update').exception('Update package scan failed')
            outcome = UpdatePackageScanOutcome(error=f'扫描更新包失败：{exc}。请检查下载目录后重试。')
        self.completed.emit(outcome)
