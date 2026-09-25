"""单次跑包队列的总用时；与各信号的实际计算耗时独立。"""
import time


class QueueElapsed:
    """使用单调时钟累计运行时间，确认暂停后停计，终局冻结，新队列才归零。"""

    def __init__(self, clock=None):
        self.clock = clock or time.monotonic
        self.started = False
        self.finished = False
        self.accumulated = 0.0
        self.active_since = None

    @property
    def running(self):
        return self.started and not self.finished and self.active_since is not None

    def start(self, now=None):
        self.started, self.finished = True, False
        self.accumulated = 0.0
        self.active_since = self.clock() if now is None else now

    def elapsed(self, now=None):
        if not self.started:
            return None
        current = self.clock() if now is None else now
        return self.accumulated + (max(0.0, current - self.active_since)
                                   if self.active_since is not None else 0.0)

    def set_paused(self, paused, now=None):
        if not self.started or self.finished:
            return
        current = self.clock() if now is None else now
        if paused and self.active_since is not None:
            self.accumulated = self.elapsed(current)
            self.active_since = None
        elif not paused and self.active_since is None:
            self.active_since = current

    def finish(self, now=None):
        if self.started and not self.finished:
            self.accumulated = self.elapsed(now)
            self.active_since = None
            self.finished = True
