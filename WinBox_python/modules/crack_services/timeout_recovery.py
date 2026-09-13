"""队列执行错误恢复策略；同目标最多三次重试，下一目标只作一次诊断。"""


class TimeoutRecovery:
    """复用冻结计划与会话；执行器完成清理后重试，明确不可重启者除外。"""

    MAX_RETRIES = 3

    def __init__(self):
        self.checking_next = False

    def run(self, worker, plan, runner_type):
        """返回单个目标的最终结果；取消优先，不发布中间失败终局。"""
        diagnostics = []
        limit = 0 if self.checking_next else self.MAX_RETRIES
        for attempt in range(limit + 1):
            if worker._cancel.is_set():
                return {"cancelled": True}
            runner = runner_type(plan, worker.progress.emit, worker.message.emit)
            worker._runner = runner
            if worker._cancel.is_set():
                runner.request_stop()
            try:
                result = runner.run()
            finally:
                worker._runner = None
            if worker._cancel.is_set() or result.get("cancelled"):
                return dict(result, cancelled=True, error="", error_code="")
            path = result.get("diagnostic_path")
            if path:
                diagnostics.append(path)
            diagnostics.extend(path for path in result.get("diagnostic_paths", ()) if path not in diagnostics)
            result = dict(result, retry_count=attempt, diagnostic_paths=tuple(diagnostics))
            if not result.get("error") or result.get("retry_allowed") is False:
                return result
            # run 已结束并完成资源释放；局部停止不设置整队取消事件。
            runner.request_stop()
            worker.message.emit(
                f"本目标第 {attempt + 1} 次执行失败，当前执行已结束。{result['error']}\n"
                + "重试将沿用已有安全检查点和已完成字典记录；没有检查点的部分从起点开始。"
                + (" 已强制结束，仅沿用已有安全点，不保证本次进度已保存。" if result.get("forced_stop") else ""), "warning")
            if attempt == limit:
                result["error"] += f"\n自动恢复 {attempt}/{limit} 轮后仍失败。"
                return result
            worker.progress.emit({"event": "retry", "phase_id": "recovery",
                                  "title": f"自动恢复 {attempt + 1}/{limit}",
                                  "detail": "复用当前目标会话，跳过已完成字典；按实际恢复文件继续。"})
        raise AssertionError("unreachable recovery attempt")

    def continue_queue(self, result):
        """本目标用尽恢复后诊断下一目标；下一目标仍失败才停止。"""
        if result.get("cancelled") or result.get("retry_allowed") is False:
            return False
        if not result.get("error"):
            self.checking_next = False
            return True
        if not self.checking_next:
            self.checking_next = True
            return True
        return False
