"""系统项目与文件清理分离；只通过注入适配器访问原生 API。"""
import time
from pathlib import Path
import os
from modules.platform_services.cleanup_file_ops import within
from modules.platform_services import cleanup_system

class SystemCleanupAdapter:
    """生产适配器；测试通过替身隔离回收站、uv 和 Windows。"""
    def __init__(self, enabled_keys=None):
        self.enabled_keys = None if enabled_keys is None else frozenset(enabled_keys)
        self.elevation_error = None

    def _run_system(self, key, operation, expected, cancel, deadline):
        from modules.platform_services.volume_cleanup_worker import ADMIN_KEYS, CleanupElevationError, run_volume_cleanup
        if self.elevation_error is not None and key in ADMIN_KEYS:
            raise CleanupElevationError(self.elevation_error)
        try:
            return run_volume_cleanup(key, operation, expected, cancel, deadline)
        except CleanupElevationError as exc:
            self.elevation_error = str(exc)
            raise

    def scan(self, spec, engine, cancel, deadline):
        if spec.kind == "system":
            if self.enabled_keys is not None and spec.key not in self.enabled_keys:
                return dict(count=0,size=0,state="勾选后扫描",pending=True,count_unknown=True,detail=spec.hint)
            from .engine import Cancelled
            try:
                value = self._run_system(spec.key, "scan", None, cancel, deadline)
            except InterruptedError:
                raise Cancelled()
            engine.system_snapshots[spec.key] = dict(value)
            return dict(value, estimate=True, count_unknown=True,
                        state="可清理" if value["size"] else "未发现可清理内容", detail=spec.hint)
        if spec.kind == "recycle":
            value = cleanup_system.recycle_snapshot()
            engine.system_snapshots[spec.key] = dict(value)
            return dict(value, state="可清空" if value["count"] else "回收站为空", detail=spec.hint)
        if spec.kind == "uv":
            root = cleanup_system.uv_cache_path(cancel)
            self._check_uv_root(root, engine)
            engine.system_snapshots[spec.key] = str(root)
            value = self._uv_totals(root, engine, cancel, deadline)
            return dict(value, actionable=True, estimate=True, state="缓存总量，工具判断可清部分", detail=spec.hint)
        raise ValueError("未知系统清理项目")

    def _check_uv_root(self, root, engine):
        """首版只适配标准 uv 缓存，拒绝把自定义工具目录或联接当成缓存。"""
        from .engine import linked
        names = {k.casefold(): str(v) for k, v in engine.variables.items()}
        local = names.get("localappdata")
        expected = Path(local)/"uv/cache" if local else None
        if expected is None or os.path.normcase(os.path.abspath(root)) != os.path.normcase(os.path.abspath(expected)):
            raise ValueError("uv 使用了自定义缓存目录，首版请通过 uv 自身工具管理，不自动清理该路径。")
        if any(within(root,p) or within(p,root) for p in engine.protected):
            raise ValueError("uv 缓存位置与保护目录冲突，已跳过。")
        for parent in (root, *root.parents):
            if parent.exists() and linked(parent):
                raise ValueError("uv 缓存路径含目录联接，已跳过。")

    def _uv_totals(self, root, engine, cancel, deadline):
        """流式统计独立缓存文件；硬链接不计入可释放容量。"""
        from .engine import walk_files
        value = dict(count=0, size=0)
        errors = []
        for _, s in walk_files(str(root), True, ("*",), engine.protected, cancel, deadline, lambda e: errors.append(str(e)) if not errors else None):
            value["count"] += 1
            value["size"] += s.st_size
        if errors:
            raise OSError("uv 缓存总量未能完整读取：" + errors[0])
        return value

    def clean(self, spec, engine, cancel, deadline):
        """确认后调用专用清理流程，返回核对后的净减少量。"""
        from .engine import guard, Cancelled
        guard(cancel, deadline)
        if spec.kind == "system":
            try:
                return self._run_system(spec.key, "clean", engine.system_snapshots[spec.key], cancel, deadline)
            except InterruptedError:
                raise Cancelled()
        if spec.kind == "recycle":
            return cleanup_system.empty_recycle(engine.system_snapshots[spec.key])
        if spec.kind == "uv":
            root = cleanup_system.uv_cache_path(cancel)
            self._check_uv_root(root, engine)
            if str(root) != engine.system_snapshots[spec.key]:
                raise ValueError("uv 缓存位置已变化，请重新扫描。")
            before = self._uv_totals(root, engine, cancel, deadline)
            try:
                message = cleanup_system.prune_uv(cancel)
            except InterruptedError:
                raise Cancelled()
            after = self._uv_totals(root, engine, cancel, deadline)
            return dict(count=max(0, before["count"]-after["count"]),
                        size=max(0, before["size"]-after["size"]), note="uv 缓存净减少量；"+message[-1000:])
        raise ValueError("未知系统清理项目。")
