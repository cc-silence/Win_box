"""Two-stage offline resources: inspect size, confirm, then download."""
from functools import partial
from threading import Event
from uuid import uuid4
from PySide6.QtCore import QObject, Signal


class CommonBundleDownloadService(QObject):
    """\u4e3b\u7ebf\u7a0b\u786e\u8ba4\u524d\u53ea\u67e5\u6e05\u5355\uff0c\u5e38\u9a7b\u670d\u52a1\u62e5\u6709\u4e0b\u8f7d\u4e0e\u9000\u51fa\u56de\u6536\u3002"""
    changed = Signal()
    progress = Signal(object)
    finished = Signal(bool, str)
    offerReady = Signal(object)

    def __init__(self, owner, kind="common"):
        super().__init__(owner)
        from .openwrt.bundle_specs import bundle_spec
        self.spec = bundle_spec(kind)
        self.owner = owner
        self.active = False
        self.phase = "idle"
        self.message = ""
        self.cancel_event = None
        self.offer = None
        self.download_size = 0

    def _available(self):
        return not self.active and not self.owner._shutting_down and not self.owner.is_busy

    def inspect(self):
        """\u540e\u53f0\u83b7\u53d6\u5927\u5c0f\uff0c\u4e0d\u521b\u5efa\u79bb\u7ebf\u5305\u6587\u4ef6\u6216\u81ea\u52a8\u4e0b\u8f7d\u3002"""
        if not self._available():
            return False
        from .openwrt.common_bundle_download import inspect_bundle
        self.offer = None
        return self._run("checking", partial(inspect_bundle, kind=self.spec.kind), self._inspected)

    def start(self):
        """\u7528\u6237\u786e\u8ba4\u540e\u4e0b\u8f7d\u540c\u4e00\u7b7e\u540d\u7248\u672c\uff0c\u4e0d\u91cd\u65b0\u8bfb\u53d6\u53ef\u80fd\u5df2\u6539\u53d8\u7684\u6e05\u5355\u3002"""
        if not self._available() or self.offer is None:
            return False
        from .openwrt.common_bundle_download import download_bundle
        raw = self.offer["manifest"]
        self.download_size = self.offer["payload"]["size"]
        self.offer = None
        return self._run("downloading", partial(download_bundle, kind=self.spec.kind, manifest=raw), self._succeeded)

    def _run(self, phase, operation, succeeded):
        self.active, self.phase = True, phase
        self.message = "\u6b63\u5728\u83b7\u53d6\u79bb\u7ebf\u5305\u5927\u5c0f\u2026" if phase == "checking" else "\u6b63\u5728\u51c6\u5907\u4e0b\u8f7d\u2026"
        self.cancel_event = Event()
        self.changed.emit()
        self.owner._start_openwrt_worker(
            "offline-bundle-" + uuid4().hex, operation, self.cancel_event,
            succeeded, self._failed, self.progress.emit, self._stage)
        self.owner.activityChanged.emit()
        return True

    def _inspected(self, result):
        """\u7ebf\u7a0b\u7ed3\u675f\u540e\u4ea4\u7ed9\u9875\u9762\u5f02\u6b65\u786e\u8ba4\uff0c\u907f\u514d\u5d4c\u5957\u4e8b\u4ef6\u5faa\u73af\u5360\u4f4f\u65e7\u4efb\u52a1\u3002"""
        if self.cancel_event.is_set() or self.owner._shutting_down:
            self._finish(False, "\u83b7\u53d6\u79bb\u7ebf\u5305\u5927\u5c0f\u5df2\u53d6\u6d88\u3002")
            return
        self.active, self.phase = False, "confirming"
        self.cancel_event = None
        self.offer = result
        self.message = ""
        self.changed.emit()
        self.offerReady.emit(result["payload"])

    def decline(self):
        """\u53d6\u6d88\u786e\u8ba4\u65f6\u4e22\u5f03\u5f53\u6b21\u6e05\u5355\uff0c\u4e0d\u4fdd\u5b58\u4e0b\u8f7d\u6388\u6743\u3002"""
        if self.phase == "confirming":
            self.offer = None
            self.phase, self.message = "idle", ""
            self.changed.emit()

    def cancel(self):
        if self.cancel_event is not None:
            self.cancel_event.set()
        self.decline()

    def _stage(self, text, _level):
        self.message = str(text)
        self.changed.emit()

    def _succeeded(self, result):
        self._finish(True, self.spec.title + "\u5305\u5df2\u4e0b\u8f7d\u5e76\u6821\u9a8c\uff0c\u65ad\u7f51\u540e\u53ef\u5728\u5f53\u524d\u8f6f\u4ef6\u4e2d\u5b89\u88c5\u3002")

    def _failed(self, summary, _detail):
        cancelled = self.cancel_event is not None and self.cancel_event.is_set()
        self._finish(False, "\u79bb\u7ebf\u5305\u4e0b\u8f7d\u5df2\u53d6\u6d88\u3002" if cancelled else str(summary))

    def _finish(self, success, message):
        self.active, self.phase = False, "idle"
        self.offer = None
        self.message = message
        self.cancel_event = None
        self.changed.emit()
        self.owner.settingsMessageGenerated.emit(message, "success" if success else "info" if "\u53d6\u6d88" in message else "error")
        self.finished.emit(success, message)
