"""无线设置的真实 Qt 线程和页面接线验证，不连接真实设备。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from dataclasses import replace
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QObject, Signal, QCoreApplication, QEvent
from PySide6.QtGui import QFontDatabase, QFont
from PySide6.QtWidgets import QApplication
from modules import resources_rc
from modules.capture_services.openwrt.models import OpenWrtConnectionState, OpenWrtSessionSnapshot, CaptureTaskType
from modules.capture_services.capture_service import CaptureService
from modules.capture_services.openwrt.signal_models import RouterSignal, SignalInventory, SignalSnapshot
from modules.capture_services.openwrt.wireless_setup_manager import WirelessSetupManager
from modules.capture_services.openwrt.wireless_setup_models import WirelessTaskResult, WirelessEnvironment
from modules.capture_services.router_signal_service import RouterSignalService
from modules.capture_services.task_controller import CaptureTaskController
from modules.capture_services.task_completion import start_capture_task
from modules.capture_services.test_wireless_setup import LuaRuntime, LuaDevice, TARGET
from modules.main_pages.packet_capture.openwrt.router_signal_page import RouterSignalPage
from modules.main_pages.packet_capture.openwrt.signal_setup_dialogs import RelayPasswordDialog, RelaySetupDialog, AccessPointSetupDialog


class Owner(QObject):
    openwrtSnapshotChanged = Signal(object)
    def __init__(self, runner):
        super().__init__()
        self.openwrt_backend = SimpleNamespace(command_runner=runner, snapshot=OpenWrtSessionSnapshot(connection_state=OpenWrtConnectionState.CONNECTED))
        self._set_state = Mock()
        self.task_controller = CaptureTaskController(self)
        self.task_controller.stateChanged.connect(self._state_changed)
        self._shutting_down = False
        self._openwrt_workers = {}

    @property
    def openwrt_snapshot(self):
        return self.openwrt_backend.snapshot

    def _state_changed(self, state, kind, session):
        CaptureService._on_task_state_changed(self, state, kind, session)

    def _start_openwrt_worker(self, session, operation, event, success, failure, progress, message):
        start_capture_task(self, session, operation, event, success, failure, progress, message)

    def _cleanup_openwrt_worker(self, key):
        self._openwrt_workers.pop(key, None)

    def cancel_openwrt_task(self):
        return self.task_controller.cancel()


@unittest.skipUnless(LuaRuntime, "Test-only Lua runtime unavailable")
class WirelessUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not QFontDatabase.families():
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
        cls.app.setFont(QFont("Microsoft YaHei", 10))

    def setUp(self):
        self.device = LuaDevice()
        self.ssh = SimpleNamespace(host_fingerprint="test-device", _client=object())
        self.runner = SimpleNamespace(run=self.device.run, ssh_client=self.ssh)
        self.owner = Owner(self.runner)
        self.signals = RouterSignalService(self.owner)
        def inventory(cancel, details=False):
            rows = tuple(RouterSignal(name, row.get("ssid", ""), row.get("mode", ""), "radio7", "5g",
                row.get("disabled") == "1", False, "inactive" if row.get("disabled") == "1" else "active",
                label=row.get("description", "")) for name, row in self.device.config["wireless"].items() if row.get(".type") == "wifi-iface")
            return SignalInventory(rows, self.device.revision()[:64])
        self.signals.manager.read = Mock(side_effect=inventory)
        self.signals._verified = True
        self.row = RouterSignal("home", "Home", "ap", "radio7", "5g", False, False, "active")
        self.signals.snapshot = SignalSnapshot(SignalInventory((self.row,), "a"*64), connected=True, stale=False)
        self.setup = self.signals.setup
        self.page = RouterSignalPage(self.signals, None)
        self.page.resize(1120, 820)
        self.page.show()
        self.wait_idle()
        self.assertTrue(self.setup.snapshot.environment.ready)

    def wait_idle(self):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.app.processEvents()
            if not self.owner._openwrt_workers and not self.owner.task_controller.busy:
                self.app.processEvents()
                if not self.owner._openwrt_workers:
                    return
            time.sleep(.002)
        self.fail("Wireless worker did not finish within bounded timeout")

    def tearDown(self):
        self.setup.cancel()
        self.wait_idle()
        self.page.dispose()
        self.page.close()
        self.page.deleteLater()
        self.owner.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


    def test_edit_missing_components_offers_install_then_resumes(self):
        from modules.common_widgets.common_dialogs import ConfirmDialog
        ready = self.setup.snapshot.environment
        self.setup.snapshot = replace(self.setup.snapshot, environment=WirelessEnvironment(missing=("wpa-cli",)))
        self.setup.install = Mock(return_value=True)
        with patch("modules.main_pages.packet_capture.openwrt.signal_setup_actions.ConfirmDialog.exec", return_value=ConfirmDialog.Accepted):
            self.page.setup_panels.edit(self.row)
        self.setup.install.assert_called_once_with(("wpa-cli",))
        self.assertFalse(self.page.setup_panels._dialogs)
        self.setup.snapshot = replace(self.setup.snapshot, environment=ready, busy=False)
        self.setup.snapshotChanged.emit(self.setup.snapshot)
        dialog = next(iter(self.page.setup_panels._dialogs))
        self.assertIsInstance(dialog, AccessPointSetupDialog)
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertEqual(dialog.name_edit.text(), self.row.ssid)

    def test_relay_table_fills_viewport_without_widening_name(self):
        panel = self.page.setup_panels
        for width in (960, 1120, 1440):
            self.page.resize(width, 820)
            for _ in range(3):
                self.app.processEvents()
            header = panel.table.horizontalHeader()
            self.assertGreaterEqual(header.length(), panel.table.viewport().width() - 2)
            self.assertLessEqual(panel.table.columnWidth(0), 240)

    def join_step(self):
        self.page.setup_panels.join_network(TARGET)
        dialog = next(iter(self.page.setup_panels._dialogs))
        self.assertIsInstance(dialog, RelayPasswordDialog)
        self.assertTrue(dialog.preview_button.isHidden())
        dialog.password.edit.setText("upstream-password")
        return dialog

    def test_scan_click_starts_worker_and_fills_public_table(self):
        self.setup.manager.scan = Mock(return_value=(TARGET,))
        panel = self.page.setup_panels
        self.assertTrue(panel.scan_button.isEnabled())
        panel.scan_button.click()
        self.wait_idle()
        self.setup.manager.scan.assert_called_once()
        self.assertEqual(panel.table.rowCount(), 1)
        self.assertEqual(panel.table.item(0, 0).text(), TARGET.ssid)
        self.assertEqual(panel.table.item(0, 1).text(), TARGET.bssid)
        self.assertTrue(panel.table.cellWidget(0, 6).isEnabled())
        self.assertLessEqual(panel.table.columnWidth(0), 240)
        self.assertGreaterEqual(panel.table_panel.height(), 300)

    def test_password_verifies_then_details_saves_real_request(self):
        dialog = self.join_step()
        cleared = []
        dialog.finished.connect(lambda _result: cleared.append(dialog.password.edit.text()))
        with patch("modules.main_pages.packet_capture.openwrt.signal_setup_actions.ConfirmDialog.exec", return_value=1):
            dialog.save_button.click()
            self.wait_idle()
            details = next(iter(self.page.setup_panels._dialogs))
            self.assertIsInstance(details, RelaySetupDialog)
            self.assertIn("已验证", details.connection_label.text())
            self.assertEqual(cleared, [""])
            self.assertIn(("uci", "rollback"), self.device.calls)
            details.name_edit.setText("Upstairs")
            details.save_button.click()
            self.wait_idle()
        self.assertFalse(self.page.setup_panels._dialogs)
        rows = [r for r in self.device.config["wireless"].values() if r.get("mode") == "sta"]
        self.assertEqual(rows[0]["description"], "Upstairs")
        self.assertEqual(rows[0]["ssid"], TARGET.ssid)
        self.assertIn(("uci", "confirm"), self.device.calls)

    def test_failed_verification_stays_in_password_step(self):
        from modules.capture_services.openwrt.signal_manager import SignalError
        dialog = self.join_step()
        with patch.object(self.setup.manager, "_wait_ready", side_effect=SignalError("authentication", "认证未完成，请检查密码或信号。")), patch(
                "modules.main_pages.packet_capture.openwrt.signal_setup_actions.ConfirmDialog.exec", return_value=1):
            dialog.save_button.click()
            self.wait_idle()
        self.assertIn(dialog, self.page.setup_panels._dialogs)
        self.assertFalse(dialog._busy)
        self.assertIn("认证未完成", dialog.status_label.text())
        self.assertFalse(any(isinstance(d, RelaySetupDialog) for d in self.page.setup_panels._dialogs))
        self.assertEqual(self.device.config["wireless"]["home"].get("disabled"), None)

    def test_close_during_verification_waits_for_recovery_and_clears_password(self):
        entered = Event()
        dialog = self.join_step()
        def wait(request, section, cancel, bssid=""):
            entered.set()
            if not cancel.wait(4):
                raise AssertionError("Cancel event was not delivered")
            raise InterruptedError("Cancelled")
        with patch.object(self.setup.manager, "_wait_ready", side_effect=wait), patch(
                "modules.main_pages.packet_capture.openwrt.signal_setup_actions.ConfirmDialog.exec", return_value=1):
            dialog.save_button.click()
            deadline = time.monotonic() + 4
            while not entered.is_set() and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.002)
            self.assertTrue(entered.is_set())
            dialog.reject()
            self.assertTrue(dialog._busy)
            self.wait_idle()
        self.assertFalse(self.page.setup_panels._dialogs)
        self.assertFalse(self.device.sessions)
        self.assertEqual(self.device.config["wireless"]["home"].get("disabled"), None)

    def test_ap_dropdowns_have_real_options_and_edits_keep_original_password(self):
        self.page.setup_panels.add_access_point("radio7", "5G")
        dialog = next(iter(self.page.setup_panels._dialogs))
        self.assertIsInstance(dialog, AccessPointSetupDialog)
        self.assertGreater(dialog.channel.count(), 1)
        self.assertGreater(dialog.bandwidth_combo.count(), 1)
        self.assertGreater(dialog.power.count(), 1)
        self.assertGreater(dialog.country.count(), 1)
        dialog.reject()
        self.page.setup_panels.edit(self.row)
        dialog = next(iter(self.page.setup_panels._dialogs))
        self.assertEqual(dialog.password.edit.text(), "")
        dialog.name_edit.setText("Updated")
        with patch("modules.main_pages.packet_capture.openwrt.signal_setup_actions.ConfirmDialog.exec", return_value=1):
            dialog.save_button.click()
            self.wait_idle()
        self.assertEqual(self.device.config["wireless"]["home"]["ssid"], "Updated")
        self.assertEqual(self.device.config["wireless"]["home"]["key"], "original-password")

    def test_install_requires_confirmation_of_actual_missing_list(self):
        env = WirelessEnvironment(missing=("wpa-cli",))
        self.setup.snapshot = replace(self.setup.snapshot, environment=env)
        self.setup.snapshotChanged.emit(self.setup.snapshot)
        self.setup.install = Mock()
        with patch("modules.common_widgets.common_dialogs.ConfirmDialog.exec", return_value=0):
            self.page.setup_panels.check_button.click()
        self.setup.install.assert_not_called()
        with patch("modules.common_widgets.common_dialogs.ConfirmDialog.exec", return_value=1):
            self.page.setup_panels.check_button.click()
        self.setup.install.assert_called_once_with(("wpa-cli",))

    def test_other_task_does_not_close_draft_and_disconnection_does(self):
        dialog = self.join_step()
        event = self.owner.task_controller.begin("device_probe", "other")
        self.assertIsNotNone(event)
        self.assertIn(dialog, self.page.setup_panels._dialogs)
        self.owner.task_controller.finish()
        self.signals.snapshot = SignalSnapshot()
        self.page.apply_snapshot(self.signals.snapshot)
        self.assertEqual(dialog.password.edit.text(), "")
        self.assertFalse(self.page.setup_panels._dialogs)


if __name__ == "__main__":
    unittest.main()
