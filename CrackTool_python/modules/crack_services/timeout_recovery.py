"""统一工作项恢复：字典、掩码及信号共用重试额度和下一项诊断状态。"""

from dataclasses import replace
from pathlib import Path


class TimeoutRecovery:
    """复用冻结计划与会话；执行器完成清理后重试，明确不可重启者除外。"""

    MAX_RETRIES = 3

    def __init__(self):
        self.checking_next = False

    def run(self, worker, plan, runner_type):
        """逐工作项执行冻结计划；失败项保留，不能将部分完成报告为穷尽。"""
        total = len(plan.dictionaries) + bool(plan.mask)
        indexes = ([-1] if plan.ssid_candidate and not plan.dictionaries else []) + list(range(1, total + 1))
        if plan.continuous_dictionaries:
            if plan.cpu_only or plan.mask or plan.ssid_candidate or len(plan.dictionaries) < 2:
                raise ValueError("Invalid continuous GPU dictionary plan")
            indexes = [0]
        if not indexes:
            return {"recovery_complete": True, "stop_queue": False, "incomplete": True, "exhausted": False,
                    "note": "当前信号没有可用名称候选，且未选择可用字典或掩码，未执行计算。"}
        failures, diagnostics = [], []
        retries = 0
        result = {}
        for index in indexes:
            current = replace(plan, selected_job=index,
                              ssid_candidate=plan.ssid_candidate if index in (-1, 1) else b"")
            label = ("信号名称" if index == -1 else f"字典 {index}/{total}（{Path(plan.dictionaries[index - 1]).name}）"
                     if 0 < index <= len(plan.dictionaries) else "掩码" if index else "信号准备")
            if plan.continuous_dictionaries:
                label = f"GPU 连续字典（{total} 个）"
            if self.checking_next:
                worker.message.emit(f"正在验证下一工作项：{label}；只执行一次，仍失败才停止整队。", "warning")
            result = self._attempt(worker, current, runner_type, label)
            retries += result.get("retry_count", 0)
            diagnostics.extend(p for p in result.get("diagnostic_paths", ()) if p not in diagnostics)
            proceed = self.continue_queue(result)
            if result.get("error"):
                failures.append(f"{label}：{result['error']}")
                if proceed:
                    worker.message.emit(f"{label}已用尽重试，保留失败记录并转到下一"
                                        + ("信号。" if result.get("error_scope") == "target" else "字典/掩码；没有剩余工作项时转到下一信号。"), "warning")
            if (not proceed or result.get("cracked") or result.get("cancelled")
                    or (result.get("error") and result.get("error_scope") == "target")):
                break
        result = dict(result, recovery_complete=True, stop_queue=not proceed, retry_count=retries,
                      diagnostic_paths=tuple(diagnostics), failed_jobs=tuple(failures))
        if failures:
            result.update(incomplete=True, exhausted=False)
            if not result.get("cracked") and not result.get("cancelled"):
                result["error"] = "\n".join(failures)
        elif not total and not result.get("cracked") and not result.get("cancelled"):
            result["note"] = "已尝试信号名称，未命中；本次未选择字典或掩码。"
        return result

    def _attempt(self, worker, plan, runner_type, label):
        """唯一重试循环；异常也进入相同结果协议，清理成功后才能创建下一执行器。"""
        diagnostics = []
        limit = 0 if self.checking_next else self.MAX_RETRIES
        for attempt in range(limit + 1):
            if worker._cancel.is_set():
                return {"cancelled": True}
            runner = None
            result = {}
            try:
                create_runner = getattr(worker, "create_runner", None)
                runner = (create_runner(runner_type, plan) if create_runner is not None
                          else runner_type(plan, worker.progress.emit, worker.message.emit))
                worker._runner = runner
                if worker._cancel.is_set():
                    result = {"cancelled": True}
                else:
                    result = runner.run()
            except InterruptedError:
                result = {"cancelled": True}
            except Exception as exc:
                result = {"error": f"{type(exc).__name__}: {exc}", "error_scope": getattr(runner, "error_scope", "target")}
            finally:
                if runner is not None:
                    try:
                        runner.request_stop()
                        runner.close()
                    except Exception as exc:
                        result = dict(result, cracked=False, exhausted=False, retry_allowed=False,
                                      error_code="cleanup_failed", can_reduce_batch=False,
                                      error=f"{result.get('error', '')}\n工作项清理失败：{exc}；停止队列以避免残留执行。")
                worker._runner = None
            if worker._cancel.is_set() or result.get("cancelled"):
                return dict(result, cancelled=True,
                            error=result.get("error", "") if result.get("retry_allowed") is False else "", error_code="")
            path = result.get("diagnostic_path")
            if path:
                diagnostics.append(path)
            diagnostics.extend(path for path in result.get("diagnostic_paths", ()) if path not in diagnostics)
            result = dict(result, retry_count=attempt, diagnostic_paths=tuple(diagnostics))
            if not result.get("error") or result.get("retry_allowed") is False:
                return result
            worker.message.emit(
                f"{label}第 {attempt + 1} 次执行失败，当前执行已结束并清理。{result['error']}\n"
                + "重试将沿用已有安全检查点和已完成字典记录；没有检查点的部分从起点开始。"
                + (" 已强制结束，仅沿用已有安全点，不保证本次进度已保存。" if result.get("forced_stop") else ""), "warning")
            if attempt == limit:
                if limit:
                    result["error"] += f"\n自动恢复 {attempt}/{limit} 轮后仍失败。"
                return result
            worker.progress.emit({"event": "retry", "phase_id": "recovery",
                                  "title": f"自动恢复 {attempt + 1}/{limit}",
                                  "detail": "复用当前目标会话，跳过已完成字典；按实际恢复文件继续。"})
        raise AssertionError("unreachable recovery attempt")

    def continue_queue(self, result):
        """本目标用尽恢复后诊断下一目标；下一目标仍失败才停止。"""
        if result.get("recovery_complete"):
            return not result.get("stop_queue")
        if result.get("cancelled"):
            return False
        if result.get("unsupported_cpu"):
            return True
        if result.get("retry_allowed") is False:
            return False
        if not result.get("error"):
            if not result.get("skipped"):
                self.checking_next = False
            return True
        if not self.checking_next:
            self.checking_next = True
            return True
        return False
