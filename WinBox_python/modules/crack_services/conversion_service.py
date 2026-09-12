"""转换常驻服务，复用文件任务的偏好、消息与进程生命周期。"""

from pathlib import Path

from PySide6.QtCore import Slot

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .handshake_conversion import ConversionRequest, FORMATS, MAX_INPUTS, run_conversion
from .wordlist_tools_service import WordlistToolsService


class ConversionService(WordlistToolsService):
    """独立任务槽；预检能力只绑定当前输入，执行时再次完整校验来源。"""

    store_key = "handshake_conversion"
    normalize_preferences = staticmethod(CaptureSettingsManager.normalize_handshake_conversion)

    def __init__(self, owner):
        super().__init__(owner)
        self._snapshot["detail"] = ""
        self._capabilities = None
        self._probe_inputs = ()
        self._source_results = {}
        self._logged_sources = set()

    @property
    def capabilities(self):
        """当前输入中至少一个来源可处理的格式并集。"""
        if tuple(self._preferences["inputs"]) != self._probe_inputs:
            return None
        return self._capabilities

    def start_async(self, probe=False):
        """冻结配置后在独立子进程预检或转换，各来源独立检查所选格式。"""
        if self._shutting_down or self._owner._shutting_down or self.is_busy:
            return False
        data = self.preferences
        if not 1 <= len(data["inputs"]) <= MAX_INPUTS:
            raise ValueError("请选择 1-1000 个本地输入文件。")
        from modules.config_services.verified_result_paths import resolve_result_path
        paths = tuple(resolve_result_path(path) for path in data["inputs"])
        output = resolve_result_path(data["output_dir"])
        if not all(paths):
            raise ValueError("输入包含无效路径，请使用本地绝对路径或已知便携令牌；不支持设备、网络、保留名或越界路径。")
        if not probe:
            if not output:
                raise ValueError("请选择有效的本地输出目录，不支持设备、网络或保留名路径。")
            if not data["formats"]:
                raise ValueError("请勾选至少一种输出格式。")
        self._source_results = {}
        self._logged_sources = set()
        if probe:
            self._capabilities = None
            self._probe_inputs = tuple(data["inputs"])
        request = ConversionRequest(
            paths, output,
            tuple(data["formats"]), probe=probe,
        )
        return self._start_request(request, f"{'检查格式能力' if probe else '批量格式转换'}：{len(request.inputs)} 个本地来源。", run_conversion)

    @Slot(object, object)
    def _on_progress(self, worker, payload):
        if payload is None:
            payload = worker.take_progress()
        if worker is not self._worker:
            return
        self._merge_sources(payload.get("source_results", ()))
        if "source_result" in payload:
            self._merge_sources((payload["source_result"],))
        if self._source_results:
            rows = tuple(self._source_results.values())
            self._snapshot["result"] = dict(
                state=self._snapshot["state"], sources=rows,
                files=tuple(map(str, dict.fromkeys(Path(path) for row in rows for path in row["files"]))),
                output_sources=sum(bool(row["files"]) for row in rows),
                output_dir=worker.request.output_dir, probe=worker.request.probe,
                unprocessed=len(worker.request.inputs) - len(rows))
        if payload.get("phase") == "来源结果":
            # 来源终态通过统一入口播报；普通进度不能再次复述详情。
            payload = dict(payload, detail=f"已处理 {payload.get('current', 0)} 个来源。")
        if payload.get("phase") == "独立进程已启动":
            payload = dict(payload, phase="读取文件", detail=(
                "正在检查文件，不生成正式结果。" if worker.request.probe else "实际转换中，正在读取并检查来源。"))
        super()._on_progress(worker, payload)

    def _merge_sources(self, rows):
        """合并逐文件提交快照；每来源终态只播报一次，终局排空沿用此入口。"""
        for row in rows:
            key = row.get("source_index", row["source"])
            self._source_results[key] = row
            if row["status"] == "publishing" or key in self._logged_sources:
                continue
            self._logged_sources.add(key)
            level = "error" if row["status"] == "failed" else "warning" if row["status"] in ("partial", "cancelled") else "success"
            self.log(f"{row['source']}：{row['detail']}", level)
            if row["output_dir"]:
                self.log(f"来源结果目录：{row['output_dir']}")
            if self._worker.request.probe:
                for fmt, reason in row["formats"].items():
                    if reason:
                        self.log(f"{row['source']}：{fmt} 不可用：{reason}", "warning")

    @Slot()
    def _on_finished(self):
        """以结构化终局判定部分失败；强制回收仍回放已提交的来源结果。"""
        worker = self._worker
        if worker is None:
            return
        self._merge_sources(worker.take_progress().get("source_results", ()))
        result = worker.result or {"sources": tuple(self._source_results.values()), "files": tuple(map(str, dict.fromkeys(
            Path(path) for row in self._source_results.values() for path in row["files"]))), "probe": worker.request.probe,
            "output_dir": worker.request.output_dir, "unprocessed": len(worker.request.inputs) - len(self._source_results)}
        cancelled = worker.cancelled or worker.cancel.is_set() or self._shutting_down
        state = "failed" if worker.error else "cancelled" if cancelled else result.get("state", "failed")
        if not worker.result:
            for row in result["sources"]:
                if row["status"] == "publishing":
                    row.update(status=state, detail=f"处理已中断；已保存 {len(row['files'])} 个文件，全部保留。")
                    for outcome in row.get("format_results", {}).values():
                        if outcome["status"] == "running":
                            outcome.update(status=state, reason="处理已中断，未完成此格式。")
        if result["probe"] and state in ("completed", "partial"):
            self._capabilities = {fmt: any(row["status"] in ("ready", "partial") and not row["formats"].get(fmt, "unsupported")
                                         for row in result["sources"]) for fmt in FORMATS}
        else:
            self._capabilities = None
        usable = sum(row["status"] in ("ready", "partial") if result["probe"] else bool(row["files"])
                     for row in result["sources"])
        warnings = sum(bool(row.get("warnings")) or row["status"] in ("partial", "failed", "cancelled", "publishing")
                       for row in result["sources"] if (row["status"] in ("ready", "partial") if result["probe"] else row["files"]))
        missing = len(result["sources"]) - usable
        result.update(state=state, output_sources=0 if result["probe"] else usable, usable_sources=usable,
                      warning_sources=warnings, no_output_sources=missing)
        detail = (f"可处理 {usable} 个来源；其中 {warnings} 来源有警告；不可处理 {missing} 个。"
                  if result["probe"] else f"已输出 {usable} 个来源，共 {len(result['files'])} 文件；其中 {warnings} 来源有警告；未输出 {missing} 个。")
        detail += f"未处理 {result['unprocessed']} 个。"
        if result["probe"]:
            detail += "本次只检查格式，未生成正式结果。"
        if cancelled or state == "cancelled":
            detail += "已取消，已保存文件全部保留。"
        if worker.error:
            detail += " " + worker.error + " 已报告成功的来源目录保留；强制停止可能留下 .conversion- 暂存目录。"
        self._merge_sources(result["sources"])
        self._snapshot.update(state=state, phase="格式能力结果" if result["probe"] else "转换结果",
                              detail=detail, error=worker.error, result=result)
        self.log(detail, "success" if state == "completed" else "warning")
        self._worker = None
        worker.deleteLater()
        self.snapshotChanged.emit(self.snapshot)
        self.activityChanged.emit()
