"""由实际 SQL 工作和已完成保存步骤驱动监督，不生成定时心跳。"""

from threading import Condition
import time


class SqlActivity:
    """累计虚拟机工作量；仅节流通知，不扫描数据，也不把密码传给监督端。"""

    def __init__(self, callback=None, interrupted=None):
        self.callback, self.interrupted = callback, interrupted
        self.phase, self.shard, self.steps = "sql", -1, 0
        self.last = time.monotonic()

    def advance(self, steps=1, force=False):
        self.steps += steps
        now = time.monotonic()
        if self.callback is not None and (force or now - self.last >= 1.0):
            self.callback(dict(shard=self.shard, phase=self.phase, steps=self.steps))
            self.last = now

    def progress(self):
        if self.interrupted is not None and self.interrupted():
            return 1
        self.advance(10000)
        return 0


class SaveActivity:
    """条件变量等待真实推进或结束；无进展期限及总保存期限均有上限。"""

    def __init__(self):
        self.condition = Condition()
        self.last = 0.0
        self.done = False

    def advance(self):
        with self.condition:
            self.last = time.monotonic()
            self.condition.notify_all()

    def finish(self):
        with self.condition:
            self.done = True
            self.condition.notify_all()

    def wait(self, idle_seconds, limit_seconds):
        started = time.monotonic()
        deadline = started + limit_seconds
        with self.condition:
            while not self.done:
                remaining = min(max(started, self.last) + idle_seconds, deadline) - time.monotonic()
                if remaining <= 0:
                    return False
                self.condition.wait(remaining)
            return True
