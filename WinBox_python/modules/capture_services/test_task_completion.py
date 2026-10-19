"""公共后台线程的结果交接、取消和退出收尾回归。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from dataclasses import replace
from threading import Event
import time
import unittest
from unittest.mock import Mock, PropertyMock, patch

from PySide6.QtCore import QCoreApplication, QObject, QThread, Slot
from .capture_service import CaptureService
from .task_completion import CaptureTaskCompletion
from .openwrt.models import OpenWrtConnectionState
from .openwrt.signal_models import SignalInventory
from .openwrt.signal_manager import SignalError


class Owner(QObject):
    def __init__(self):
        super().__init__()
        self._openwrt_workers = {}
        self.events = []

    def _cleanup_openwrt_worker(self, key):
        self.events.append(("cleanup", key))
        self._openwrt_workers.pop(key, None)

    def _on_openwrt_worker_failed(self, summary, detail):
        self.events.append(("failure", summary, detail))

    @Slot(object)
    def progress(self, value):
        self.events.append(("progress", value))

    @Slot(str, str)
    def message(self, text, level):
        self.events.append(("message", text, level))


class TaskCompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def wait_idle(self, owner):
        deadline = time.monotonic() + 5
        while owner._openwrt_workers and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.assertFalse(owner._openwrt_workers, "Worker failed to finish")

    def start(self, owner, key, operation, success, failure=None, progress=None, message=None):
        CaptureService._start_openwrt_worker(owner, key, operation, Event(), success,
                                           failure, progress, message)

    def test_success_waits_for_finished_thread_and_keeps_ownership_until_callback(self):
        owner = Owner()
        seen, finalized = [], Event()
        def operation(cancel):
            try:
                return "result"
            finally:
                finalized.set()
        def success(result):
            seen.append((result, finalized.is_set(), QThread.currentThread() == self.app.thread(),
                         owner._openwrt_workers["one"][0].isFinished()))
            owner.events.append(("success", result))
        self.start(owner, "one", operation, success)
        self.wait_idle(owner)
        self.assertEqual(seen, [("result", True, True, True)])
        self.assertEqual(owner.events, [("success", "result"), ("cleanup", "one")])
        owner.deleteLater()

    def test_failure_preserves_details_and_cleans_up(self):
        owner = Owner()
        def operation(cancel):
            raise ValueError("synthetic failure")
        self.start(owner, "one", operation, Mock())
        self.wait_idle(owner)
        self.assertEqual(owner.events[0], ("failure", "synthetic failure", "ValueError('synthetic failure')"))
        self.assertEqual(owner.events[-1], ("cleanup", "one"))
        owner.deleteLater()

    def test_progress_and_messages_remain_live(self):
        owner = Owner()
        self.start(owner, "one", lambda cancel, progress, message:
                   (progress("step"), message("working", "info"), "done")[-1],
                   lambda value: owner.events.append(("success", value)),
                   progress=owner.progress, message=owner.message)
        self.wait_idle(owner)
        self.assertEqual(owner.events, [
            ("progress", "step"), ("message", "working", "info"),
            ("success", "done"), ("cleanup", "one")])
        owner.deleteLater()

    def test_cancel_reaches_worker_before_terminal_delivery(self):
        owner, started, event = Owner(), Event(), Event()
        def operation(cancel):
            started.set()
            if not cancel.wait(2):
                raise RuntimeError("Cancellation not received")
            raise RuntimeError("cancelled")
        CaptureService._start_openwrt_worker(owner, "one", operation, event, Mock())
        self.assertTrue(started.wait(1))
        event.set()
        self.wait_idle(owner)
        self.assertEqual(owner.events[0][1], "cancelled")
        self.assertEqual(owner.events[-1], ("cleanup", "one"))
        owner.deleteLater()

    def test_callback_exception_still_cleans_and_drops_result_references(self):
        owner = Owner()
        def bad_callback(result):
            raise ValueError("callback failed")
        completion = CaptureTaskCompletion(owner, "one", bad_callback, Mock())
        completion.succeeded(object())
        with self.assertRaisesRegex(ValueError, "callback failed"):
            completion.publish()
        self.assertEqual(owner.events, [("cleanup", "one")])
        self.assertIsNone(completion._outcome)
        self.assertIsNone(completion._owner)
        self.assertIsNone(completion._success)
        owner.deleteLater()

    def test_missing_result_reports_failure_once(self):
        owner = Owner()
        completion = CaptureTaskCompletion(owner, "one", Mock(), owner._on_openwrt_worker_failed)
        completion.publish()
        completion.publish()
        self.assertEqual([event[0] for event in owner.events], ["failure", "cleanup"])
        owner.deleteLater()

    def connected_service(self):
        service = CaptureService()
        service.openwrt_backend.snapshot = replace(
            service.openwrt_backend.snapshot, connection_state=OpenWrtConnectionState.CONNECTED)
        signals = service.router_signals
        signals.snapshot = replace(signals.snapshot, connected=True)
        return service

    def test_signal_install_refresh_can_repeat_without_reusing_live_worker_callbacks(self):
        service = self.connected_service()
        signals = service.router_signals
        reads = []
        signals.manager.install_auto = lambda *args, **kwargs: dict(lua=True, uci=True, ubus=True, jsonc=True)
        def read(*args, **kwargs):
            reads.append(1)
            return SignalInventory(revision="a" * 64)
        signals.manager.read = read
        with patch.object(type(service.openwrt_backend.ssh_client), "connected",
                          new_callable=PropertyMock, return_value=True):
            for _ in range(50):
                self.assertTrue(signals.install_dependencies())
                self.wait_idle(service)
                self.assertFalse(signals.active)
                self.assertFalse(service.task_controller.busy)
        self.assertEqual(len(reads), 50)
        service.deleteLater()

    def test_shutdown_waits_for_result_delivery_before_backend_cleanup(self):
        service = self.connected_service()
        started = Event()
        def install(device, cache, cancel, message):
            started.set()
            if not cancel.wait(2):
                raise RuntimeError("Shutdown did not cancel the task")
            raise SignalError("cancelled", "cancelled")
        service.router_signals.manager.install_auto = install
        cleanup = Mock()
        service._shutdown_maintenance.start = cleanup
        with patch.object(type(service.openwrt_backend.ssh_client), "connected",
                          new_callable=PropertyMock, return_value=True):
            self.assertTrue(service.router_signals.install_dependencies())
            self.assertTrue(started.wait(1))
            service.shutdown()
            cleanup.assert_not_called()
            self.wait_idle(service)
        cleanup.assert_called_once()
        self.assertFalse(service.router_signals.active)
        self.assertFalse(service.task_controller.busy)
        service.deleteLater()


if __name__ == "__main__":
    unittest.main()
