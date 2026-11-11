"""清理任务控制器：后台线程只操作服务，界面通过信号订阅。"""
import os
from pathlib import Path
from threading import Event
from PySide6.QtCore import QObject, QThread, Signal
from modules.config_manager import BASE_DIR
from .catalog import load_rules
from .engine import Cancelled, CleanupEngine

class _Worker(QThread):
    progress = Signal(object)
    outcome = Signal(object)
    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.cancel = Event()

    def run(self):
        """后台执行有界任务，所有异常转换为可见结果。"""
        try:
            value = self.operation(self.cancel, self.progress.emit)
            result = dict(ok=True, value=value)
        except Cancelled:
            result = dict(ok=False, cancelled=True)
        except Exception as exc:
            result = dict(ok=False, error=str(exc))
        self.outcome.emit(result)

class CleanupController(QObject):
    """一次只运行一个扫描或清理，关闭和页面回收前必须等待 finished。"""
    progress = Signal(object)
    finished = Signal(object)
    activityChanged = Signal()

    def __init__(self, parent=None, engine_factory=None, custom_paths_manager=None, download_busy=None):
        super().__init__(parent)
        self.worker = None
        self.engine = None
        self._outcome = None
        self.running_keys = set()
        self.running_names = set()
        self.npm_targets = []
        self.npm_unknown = False
        self._custom_manager = custom_paths_manager
        self._custom_snapshot = None
        self._download_busy = download_busy
        self._scan_keys = None
        self._factory = engine_factory or self._make_engine

    @property
    def active(self):
        return self.worker is not None

    @property
    def paths_manager(self):
        """延迟构造路径配置管理器，打开清理页面不扫描用户目录。"""
        if self._custom_manager is None:
            from .custom_paths import CustomCleanupPaths
            self._custom_manager = CustomCleanupPaths()
        return self._custom_manager

    def invalidate_scan(self):
        """配置变更后丢弃旧清单，活动任务中禁止更改。"""
        if self.active:
            raise RuntimeError("请先等待清理任务结束。")
        if self.engine is not None:
            self.engine.close()
            self.engine = None
        self._custom_snapshot = None

    def _make_engine(self):
        """在后台读取规则和系统路径，复用 Windows 原生进程快照，不启动外部程序。"""
        from modules.platform_services.cleanup_npm import cleanup_processes_for_names
        variables = {k: v for k, v in os.environ.items()}
        home = Path.home()
        variables.setdefault("LocalAppData", str(home/"AppData/Local"))
        variables.setdefault("AppData", str(home/"AppData/Roaming"))
        variables.setdefault("WinDir", os.environ.get("SystemRoot", "C:\\Windows"))
        variables.setdefault("ProgramData", "C:\\ProgramData")
        variables.setdefault("UserProfile", str(home))
        from PySide6.QtCore import QStandardPaths
        protected = [BASE_DIR]
        for location in (QStandardPaths.DownloadLocation, QStandardPaths.DesktopLocation, QStandardPaths.DocumentsLocation,
                         QStandardPaths.PicturesLocation, QStandardPaths.MoviesLocation, QStandardPaths.MusicLocation):
            path = QStandardPaths.writableLocation(location)
            if path:
                protected.append(Path(path))
        protected.extend(home/name for name in ("Downloads", "Desktop", "Documents", "Pictures", "Videos", "Music"))
        rules = load_rules(BASE_DIR/"bin/cleanup")
        from .catalog import FileRule
        selected = lambda key: self._scan_keys is None or key in self._scan_keys
        if selected("firefox"):
            from modules.platform_services.cleanup_browser_paths import portable_firefox_cache_paths
            rules["firefox"] += tuple(FileRule(path, ("*",), True) for path in portable_firefox_cache_paths())
        self._custom_snapshot = None
        custom_roots = ()
        if selected("custom_paths"):
            self._custom_snapshot = self.paths_manager.load()
            custom_roots = self.paths_manager.active_paths(self._custom_snapshot, containers=protected)
        rules["custom_paths"] = tuple(FileRule(str(root), ("*",), True) for root in custom_roots)
        from .system_adapter import SystemCleanupAdapter
        from .downloaded_packages import DownloadedPackagePolicy, KEY
        policy = DownloadedPackagePolicy(busy=self._download_busy, enabled=self._scan_keys is None or KEY in self._scan_keys)
        return CleanupEngine(rules, variables, protected,
                             lambda names: bool(cleanup_processes_for_names(names)), SystemCleanupAdapter(self._scan_keys),
                             custom_roots=custom_roots, file_policies={KEY: policy}, selected_keys=self._scan_keys)

    def _start(self, operation):
        if self.active:
            return False
        self._outcome = None
        self.worker = _Worker(operation, self)
        self.worker.progress.connect(self.progress)
        self.worker.outcome.connect(self._save_outcome)
        self.worker.finished.connect(self._settled)
        self.worker.start()
        self.activityChanged.emit()
        return True

    def preflight(self, keys):
        """后台只读检查勾选的软件进程，供界面统一提醒；不会结束任何进程。"""
        from .catalog import SPECS
        def operation(cancel, report):
            from modules.platform_services.cleanup_npm import cleanup_processes_for_names
            if cancel.is_set():
                raise Cancelled()
            specs = [s for s in SPECS if s.key in keys and s.processes]
            names = {n.casefold() for s in specs for n in s.processes}
            processes = cleanup_processes_for_names(names) if names else []
            running = {p["name"].casefold() for p in processes}
            if cancel.is_set():
                raise Cancelled()
            matched = [s for s in specs if running.intersection(n.casefold() for n in s.processes)]
            self.running_keys = {s.key for s in matched}
            self.running_names = running
            self.npm_targets = [p for p in processes if p.get("npm_identity")]
            self.npm_unknown = any(p.get("npm_unknown") for p in processes)
            return [s.title for s in matched]
        return self._start(operation)

    @property
    def force_stop_keys(self):
        """只返回刚才确实检测到可关闭进程的分类，不按潜在进程名猜测。"""
        from .catalog import SPECS
        from modules.platform_services.cleanup_processes import FORCE_NAMES
        names = self.running_names.intersection(FORCE_NAMES)
        result = {s.key for s in SPECS if s.key in self.running_keys
                  and names.intersection(n.casefold() for n in s.processes)}
        if "npm" in self.running_keys and self.npm_targets:
            result.add("npm")
        return result

    def force_stop(self, keys):
        """仅使用刚才预检且用户确认的分类，后台结束后仍由扫描确认可用。"""
        from .catalog import SPECS
        from modules.platform_services.cleanup_processes import FORCE_NAMES, stop_confirmed_software
        if self.active:
            return False
        selected = set(keys).intersection(self.force_stop_keys)
        names = {n.casefold() for s in SPECS if s.key in selected for n in s.processes}.intersection(FORCE_NAMES, self.running_names)
        npm_targets = list(self.npm_targets) if "npm" in selected else []
        self.running_keys = set()
        self.running_names = set()
        self.npm_targets = []
        self.npm_unknown = False
        if not names and not npm_targets:
            return False
        def operation(cancel, report):
            try:
                result = stop_confirmed_software(names, cancel) if names else dict(remaining=[], failures=[], diagnostics=[])
                if npm_targets:
                    from modules.platform_services.cleanup_npm import stop_confirmed_npm
                    npm_result = stop_confirmed_npm(npm_targets, cancel)
                    for key in ("remaining", "failures", "diagnostics"):
                        result.setdefault(key, []).extend(npm_result.get(key, []))
                return result
            except InterruptedError:
                raise Cancelled()
        return self._start(operation)

    def scan(self, keys=None):
        """清理旧扫描清单后后台重新扫描，不在主线程执行文件 IO。"""
        if self.active:
            return False
        self._scan_keys = None if keys is None else frozenset(keys)
        def operation(cancel, report):
            if self.engine:
                self.engine.close()
                self.engine = None
            self.engine = self._factory()
            return self.engine.scan(cancel, report)
        return self._start(operation)

    def clean(self, keys):
        """只接收界面明确勾选的分类 ID，不能传入任意文件路径。"""
        if not self.engine or not self.engine.complete:
            return False
        def operation(cancel, report):
            try:
                if "custom_paths" in keys and self._custom_snapshot != self.paths_manager.load():
                    raise ValueError("自定义清理路径已变化，请重新扫描。")
                return self.engine.clean(tuple(keys), cancel, report)
            finally:
                self.engine.complete = False
        return self._start(operation)

    def cancel(self):
        """请求后台在下一次文件操作前停止，不强制终止线程。"""
        if self.worker:
            self.worker.cancel.set()

    def _save_outcome(self, result):
        self._outcome = result

    def _settled(self):
        worker = self.worker
        self.worker = None
        worker.deleteLater()
        result = self._outcome or dict(ok=False, error="清理任务没有返回结果。")
        if self.engine and hasattr(self.engine, "last_result"):
            result["summary"] = dict(self.engine.last_result)
        self.finished.emit(result)
        self.activityChanged.emit()

    def dispose(self):
        """只在后台完成后释放扫描结果，活动任务由所有者先取消。"""
        if self.active:
            raise RuntimeError("清理任务尚未结束")
        if self.engine:
            self.engine.close()
            self.engine = None
