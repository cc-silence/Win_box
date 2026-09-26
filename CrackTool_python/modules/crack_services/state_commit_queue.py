"""Serialized durable state commits with bounded, coalesced pending snapshots."""
from dataclasses import asdict
from threading import Thread
from PySide6.QtCore import QObject, Signal, Qt
from .history_service import HistoryData
from .models import TargetGroup


class StateCommitQueue(QObject):
    completed = Signal(int, object)
    _returned = Signal(int, object)

    def __init__(self, store, history_store, parent=None):
        super().__init__(parent)
        self.store, self.history_store = store, history_store
        self.serial = 0
        self._active = None
        self._waiting = None
        self._returned.connect(self._finish, Qt.QueuedConnection)

    @property
    def pending(self):
        return self._active is not None or self._waiting is not None

    def submit(self, data):
        self.serial += 1
        job = (self.serial, data)
        if self._active is None:
            self._start(job)
        else:
            # Full snapshots include the unacknowledged completion outbox.
            # At most one in-flight and one pending snapshot are retained.
            self._waiting = job
        return self.serial

    def _start(self, job):
        self._active = job
        Thread(target=self._run, args=job, daemon=True,
               name="WiKeyStateCommit").start()

    def _run(self, serial, data):
        result = {"warning": "", "error": "", "history_error": "",
                  "delivered": 0, "history": None}
        try:
            payload = data
            if data.get("build") is not None:
                # 主线程传冻结快照引用，序列化在这里做，不堵界面。
                targets, groups, root_order, resolved = data["build"]()
                payload = {"targets": targets, "groups": groups, "root_order": root_order,
                           "completion_outbox": data["completion_outbox"],
                           "completion_sequence": data["completion_sequence"]}
                result["legacy_passwords"] = resolved
            result["warning"] = self.store.save(**payload) or ""
            pending = payload["completion_outbox"]
            if pending and self.history_store is not None:
                try:
                    # History and its deletion watermark are one serialized
                    # read/merge/write transaction across both writers.
                    with self.history_store._snapshots._guard.lock:
                        history = HistoryData()
                        history.store = self.history_store
                        history._accept(history.store.load_state())
                        for entry in pending:
                            record, group = entry["target"], entry["group"]
                            warning = history.record_completed(
                                history.target(record), TargetGroup(**group) if group else None,
                                record["final_password"], record["final_password_encoded"],
                                entry["presets"], sequence=entry["sequence"])
                            if warning:
                                result["warning"] += warning
                        result["history"] = {"targets": history.records,
                            "groups": [asdict(group) for group in history.groups],
                            "root_order": history.root_order,
                            "completion_sequence": history.sequence}
                        result["history_revision"] = history.store._snapshots.revision
                except (OSError, ValueError) as exc:
                    result["history_error"] = str(exc)
                else:
                    warning = self.store.save(**dict(payload, completion_outbox=[])) or ""
                    result["warning"] += warning
                    result["delivered"] = max(entry["sequence"] for entry in pending)
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        self._returned.emit(serial, result)

    def _finish(self, serial, result):
        self._active = None
        waiting, self._waiting = self._waiting, None
        if waiting is not None:
            self._start(waiting)
        self.completed.emit(serial, result)
