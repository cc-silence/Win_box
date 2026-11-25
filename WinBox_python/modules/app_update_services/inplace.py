"""纯资源更新的就地安装：不退出 WinBox，仍复用持久事务与回滚。"""
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .planner import requires_restart
from .transaction import apply


class InplaceInstall(QThread):
    """后台替换已下载的资源；涉及主程序、受占用文件或取消请求时安全收尾。"""

    result = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    progress = Signal(int, int, str)

    def __init__(self, root, stage, catalog, desktop=None, parent=None):
        super().__init__(parent)
        self.root = Path(root)
        self.stage = Path(stage)
        self.catalog = catalog
        self.desktop = Path(desktop) if desktop else None
        self.cancel_event = threading.Event()

    def cancel(self):
        """请求取消；事务在阶段边界检查，失败时仍按日志回滚。"""
        self.cancel_event.set()

    def _check_cancel(self):
        if self.cancel_event.is_set():
            raise InterruptedError("Update cancelled")

    def _progress(self, done, total, path):
        self._check_cancel()
        self.progress.emit(done, total, path)

    def run(self):
        try:
            self._check_cancel()
            def prepare(plan):
                self._check_cancel()
                if requires_restart(plan):
                    raise ValueError("This update requires restarting WinBox")
            outcome = apply(self.root, self.stage, self.catalog,
                            prepare=prepare,
                            progress=self._progress)
            from .official_config_install import apply_inplace_snapshot
            apply_inplace_snapshot(self.root, self.stage, self.catalog)
            payload = {"status": "applied", "plan": outcome,
                       "archive_path": "", "archive_error": ""}
            if self.desktop is not None:
                from .archive import create_desktop_archive
                try:
                    payload["archive_path"] = str(create_desktop_archive(
                        self.root, self.catalog, self.desktop,
                        progress=self._progress, cancel=self.cancel_event.is_set))
                except InterruptedError:
                    raise
                except Exception as exc:
                    payload["archive_error"] = str(exc)
            self._check_cancel()
            self.result.emit(payload)
        except InterruptedError:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))
