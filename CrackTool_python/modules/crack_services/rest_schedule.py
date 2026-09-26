"""队列级定时休息：引擎确认暂停后计时，工作项门闩防止换项绕过休息。"""
import math
import time
from threading import Event
from PySide6.QtCore import QObject, QTimer, Signal, Qt


class RestControlledRunner:
    """包装一个执行器；仅队列线程等待许可，主线程从不等待后台。"""

    def __init__(self, controller, factory, plan, message):
        self.controller = controller
        self.gate = Event()
        self.finished_event = Event()
        self.raw = factory(plan, self._report, message)

    def __getattr__(self, name):
        return getattr(self.raw, name)

    def _report(self, payload):
        self.controller.reported.emit(self, dict(payload), time.monotonic())

    def run(self):
        self.controller.ready.emit(self)
        self.gate.wait()
        if self.controller.cancel.is_set():
            return {"cancelled": True}
        try:
            return self.raw.run()
        finally:
            self.finished_event.set()
            self.controller.finished.emit(self, time.monotonic())


class RestSchedule(QObject):
    """队列共用运行时间账本：包含准备和切换，排除暂停和休息。"""

    ready = Signal(object)
    reported = Signal(object, dict, float)
    finished = Signal(object, float)

    def __init__(self, worker, interval_minutes, rest_minutes, clock=None, *, enabled=True):
        super().__init__(worker)
        self.worker = worker
        self.cancel = worker._cancel
        self.clock = clock or time.monotonic
        self.interval = interval_minutes * 60
        self.duration = rest_minutes * 60
        self.enabled = bool(enabled)
        self.enabled_at = self.clock()
        self.worked = 0.0
        self.active_since = self.enabled_at if self.enabled else None
        self.phase = ""
        self.runner = None
        self.started = False
        self.paused = False
        self.manual = False
        self.pending = ""
        self.resume_after_ack = False
        self.pause_for_rest = False
        self.rest_until = None
        self.closed = False
        # 这是业务截止时间，不通过轮询检查引擎；引擎状态只由报告驱动。
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.setTimerType(Qt.PreciseTimer)
        self.deadline.timeout.connect(self._deadline)
        self.countdown = QTimer(self)
        self.countdown.setInterval(1000)
        self.countdown.timeout.connect(self._publish)
        self.ready.connect(self._ready, Qt.QueuedConnection)
        self.reported.connect(self._report, Qt.QueuedConnection)
        self.finished.connect(self._finished, Qt.QueuedConnection)
        if self.enabled:
            self._arm(self.interval)

    def wrap(self, factory, plan, message):
        return RestControlledRunner(self, factory, plan, message)

    def _account(self, now):
        if self.enabled and self.active_since is not None:
            self.worked += max(0.0, now - self.active_since)
            self.active_since = max(now, self.active_since)

    def update_settings(self, enabled, interval_minutes, rest_minutes):
        """Apply live policy without reordering engine pause acknowledgements."""
        if self.closed or self.cancel.is_set():
            return
        values = (bool(enabled), interval_minutes * 60, rest_minutes * 60)
        if values == (self.enabled, self.interval, self.duration):
            return
        now = self.clock()
        self._account(now)
        was_enabled, old_duration = self.enabled, self.duration
        self.enabled, self.interval, self.duration = values
        if self.enabled != was_enabled:
            self.worked = 0.0
            self.enabled_at = now
        self.active_since = now if self.enabled and not self.paused and self.rest_until is None else None
        if self.pending:
            # Preserve the existing acknowledgement deadline.
            if not self.enabled and self.pending == "pause" and not self.manual:
                self.resume_after_ack = True
            self._publish()
            return
        if not self.enabled:
            self.deadline.stop()
            if self.rest_until is not None and not self.manual:
                self._resume()
            else:
                self._publish()
            return
        if self.rest_until is not None:
            self.rest_until += self.duration - old_duration
            self._arm(self.rest_until - now)
        elif not self.manual:
            self._schedule_work()
        self._publish()

    def _arm(self, seconds):
        self.deadline.start(max(1, math.ceil(seconds * 1000)))

    def _schedule_work(self):
        if self.pending or self.manual or self.rest_until is not None or self.closed:
            return
        self.deadline.stop()
        if not self.enabled or self.paused or self.active_since is None:
            return
        remaining = self.interval - self.worked - max(0, self.clock() - self.active_since)
        if remaining > 0:
            self._arm(remaining)
        elif (self.runner is not None and self.started
              and (self.phase == "compute" or self.phase.endswith(":compute"))):
            self._request(True)
        else:
            # Wait for an engine event or the next work-item gate, never poll.
            self._publish()

    def _publish(self):
        if self.closed:
            text = ""
        elif self.manual:
            text = "已手动暂停，不会自动继续"
        elif self.rest_until is not None:
            remaining = max(0, math.ceil(self.rest_until - self.clock()))
            text = f"休息中，剩余 {remaining // 60:02d} 分 {remaining % 60:02d} 秒"
        elif self.pending == "pause":
            text = "正在等待引擎确认暂停…"
        elif self.pending == "resume":
            text = "正在等待引擎确认继续…"
        elif self.enabled and self.worked >= self.interval:
            text = "已到休息时间，等待引擎可暂停…"
        else:
            text = ""
        self.worker.progress.emit({"event": "rest_status", "text": text,
                                   "can_hold": bool(text) and not self.manual and not self.closed})

    def _ready(self, runner):
        if self.closed or self.cancel.is_set():
            runner.gate.set()
            return
        self._account(self.clock())
        self.runner, self.started, self.paused = runner, False, False
        self.phase = ""
        if self.manual:
            self.paused = True
            self.active_since = None
            self.worker.progress.emit({"paused": True, "active_at": self.clock()})
            self._publish()
        elif self.rest_until is not None:
            self.paused = True
            self.active_since = None
            self.worker.progress.emit({"paused": True, "active_at": self.clock()})
            self._publish()
        elif self.enabled and self.worked >= self.interval:
            self.paused = True
            self.worker.progress.emit({"paused": True, "active_at": self.clock()})
            self._begin_rest()
        else:
            self._release()

    def _release(self):
        self.started, self.paused = True, False
        self.active_since = self.clock() if self.enabled else None
        self.worker.progress.emit({"paused": False, "active_at": self.clock()})
        self.runner.gate.set()
        self._schedule_work()
        self._publish()

    def _report(self, runner, payload, stamp):
        if self.closed or runner is not self.runner:
            return
        stamp = max(stamp, self.enabled_at, self.active_since or 0)
        self._account(stamp)
        self.phase = str(payload.get("phase_id", self.phase))
        if payload.get("event") == "execution_finished":
            self.pending = ""
            self.active_since = stamp if self.enabled and not self.paused and self.rest_until is None else None
            self._schedule_work()
            self._publish()
            return
        if "paused" in payload:
            self.paused = bool(payload["paused"])
            self.active_since = None
            self.pending = ""
            self.deadline.stop()
            self.worker.progress.emit(payload)
            if self.paused:
                if self.pause_for_rest:
                    self.worked = 0.0
                if self.manual:
                    self._publish()
                elif self.resume_after_ack or not self.enabled:
                    self.resume_after_ack = False
                    self._resume()
                else:
                    self._begin_rest()
            else:
                self.rest_until = None
                self.countdown.stop()
                if self.enabled:
                    self.active_since = stamp
                    self._schedule_work()
                self._publish()
                if self.manual:
                    self._request(True)
            return
        if payload.get("pause_error") and self.pending:
            self.worker.progress.emit(payload)
            self._fail("引擎未确认暂停或继续")
            return
        self.active_since = stamp if self.enabled and not self.paused and self.rest_until is None else None
        self.worker.progress.emit(payload)
        self._schedule_work()

    def _finished(self, runner, stamp):
        if self.closed or runner is not self.runner:
            return
        self._account(stamp)
        self.active_since = stamp if self.enabled and not self.paused and not self.manual and self.rest_until is None else None
        self.runner = None
        self.started = False
        self.phase = ""
        self.pending = ""
        if self.resume_after_ack and self.pause_for_rest and not self.manual:
            self.worked = 0.0
        self.resume_after_ack = False
        self._schedule_work()
        self._publish()

    def _begin_rest(self):
        self.active_since = None
        self.rest_until = self.clock() + self.duration
        self.worked = 0.0
        self._arm(self.duration)
        self.countdown.start()
        self._publish()

    def _pause_target_finished(self):
        finished = getattr(self.runner, "finished_event", None)
        if finished is not None and finished.is_set():
            return True
        check = getattr(self.runner, "pause_target_finished", None)
        return bool(check is not None and check())

    def _request(self, paused):
        if self.runner is None:
            return False
        if self._pause_target_finished():
            self.pending = ""
            self.deadline.stop()
            return True
        if paused:
            self.pause_for_rest = not self.manual
        self.pending = "pause" if paused else "resume"
        self._arm(15)
        if not self.runner.request_pause(paused):
            self.pending = ""
            if self._pause_target_finished():
                self.deadline.stop()
                return True
            self._fail("当前引擎拒绝暂停或继续请求")
            return False
        self._publish()
        return True

    def _resume(self):
        self.rest_until = None
        self.countdown.stop()
        if self.runner is None:
            self.deadline.stop()
            self.paused = False
            self.active_since = self.clock() if self.enabled else None
            self._schedule_work()
            self._publish()
            return True
        if not self.started:
            self.deadline.stop()
            self._release()
            return True
        return self._request(False)

    def manual_pause(self, paused):
        """手动暂停撤销自动唤醒；继续可提前结束休息，待确认请求不能乱序。"""
        if self.closed or self.cancel.is_set():
            return False
        self.manual = bool(paused)
        self.rest_until = None
        self.countdown.stop()
        if self.pending == "pause":
            self.resume_after_ack = not paused
            self._publish()
            return True
        if self.pending == "resume":
            # 继续确认到达后再请求手动暂停，不能覆盖 Hashcat 的待确认命令。
            self._publish()
            return True
        self.deadline.stop()
        if paused:
            if self.paused or self.runner is None or not self.started:
                self._publish()
                return True
            return self._request(True)
        return self._resume()

    def _deadline(self):
        if self.closed or self.cancel.is_set():
            self.close()
            return
        if self.pending:
            if self._pause_target_finished():
                self.pending = ""
                self.deadline.stop()
                self._publish()
            else:
                self._fail("15 秒内未收到引擎确认")
        elif self.rest_until is not None:
            if self.clock() < self.rest_until:
                self._arm(self.rest_until - self.clock())
            elif not self.manual:
                self._resume()
        elif self.enabled and not self.manual and self.active_since is not None:
            self._account(self.clock())
            self._schedule_work()

    def _fail(self, reason):
        self.worker.message.emit(f"定时休息失败：{reason}。已请求停止队列，请检查引擎状态后重试。", "error")
        self.worker.runner_request_stop()

    def close(self):
        """停止、退出和队列结束时取消所有截止动作并释放等待，绝不自动重启。"""
        self.closed = True
        self.deadline.stop()
        self.countdown.stop()
        if self.runner is not None:
            self.runner.gate.set()
        self._publish()
