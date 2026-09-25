"""Bound CPU checkpoint I/O without advancing beyond completed batches."""

import time


class CpuCheckpoint:
    """Single-run coalescer; boundary flushes keep pause/stop resumable.

    A crash may replay work since the last commit, never skip it. No timer or
    background writer: only the queue thread owns pending state and disk I/O.
    """

    INTERVAL_SECONDS = 2.0

    def __init__(self, save, clock=None):
        self._save = save
        self._clock = clock or time.monotonic
        self._last_commit = None
        self._pending = None
        self._failed = False

    def update(self, data):
        self._pending = data
        now = self._clock()
        if self._last_commit is None or now - self._last_commit >= self.INTERVAL_SECONDS:
            self.flush()

    def flush(self):
        if self._pending is None or self._failed:
            return
        try:
            self._save(self._pending)
        except Exception:
            # Do not retry a failed disk commit from the caller's finally.
            self._failed = True
            raise
        self._pending = None
        self._last_commit = self._clock()
