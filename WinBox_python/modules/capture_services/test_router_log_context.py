"""路由器导出当前设备信息回归；只使用内存快照、临时 ZIP 和离屏界面。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import json
import tempfile
import time
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QWidget
from modules.display_privacy import DisplayPrivacy,Masker,masker_for
from modules.log_services import export_logs,LogExportService
from modules.main_pages.info_panel import InfoPanel
from modules.capture_services.openwrt.diagnostic_context import router_context_json
from modules.capture_services.openwrt.device_probe import OpenWrtDeviceProbe
from modules.capture_services.openwrt.models import (
    OpenWrtDeviceInfo,OpenWrtRadioInfo,OpenWrtSessionSnapshot,OpenWrtConnectionState,
    DependencyInfo,DependencyState,
)


def snapshot(version="23.05.5"):
    return OpenWrtSessionSnapshot(connection_state=OpenWrtConnectionState.CONNECTED,
        device=OpenWrtDeviceInfo(model="AX6088",version=version,target="mediatek/filogic",
            hostname="private-host",package_architecture="aarch64_cortex-a53",package_manager="opkg",
            architecture="aarch64",kernel_version="5.15.167",sftp_available=True,
            radios=(OpenWrtRadioInfo("radio0",bands=("2.4G",),interfaces=("private-interface",),channel=13),)),
        dependencies=(DependencyInfo("pmkid","PMKID",DependencyState.READY,detail="hcxdumptool 6.2.4"),))


class ContextTests(unittest.TestCase):
    def test_current_device_fields_and_version_retained_without_private_identifiers(self):
        raw=router_context_json(snapshot(),Masker())
        data=json.loads(raw)
        self.assertEqual(data["device"]["model"],"AX6088")
        self.assertEqual(data["device"]["target"],"mediatek/filogic")
        self.assertEqual(data["device"]["version"],"23.05.5")
        self.assertEqual(data["device"]["radios"][0]["channel"],13)
        self.assertIn("6.2.4",data["dependencies"][0]["detail"])
        for value in ("private-host","private-interface","password","private_key"):
            self.assertNotIn(value,raw)

    def test_unlogged_and_connecting_do_not_export_stale_device(self):
        for state in (OpenWrtConnectionState.DISCONNECTED,OpenWrtConnectionState.CONNECTING):
            data=json.loads(router_context_json(replace(snapshot(),connection_state=state),Masker()))
            self.assertIsNone(data["device"])
            self.assertNotIn("dependencies",data)

    def test_dependency_details_always_redacted(self):
        state=replace(snapshot(),dependencies=(DependencyInfo("pmkid","PMKID",DependencyState.UNKNOWN,
            detail="LabNetwork 12:34:56:78:9a:bc\npassword=do-not-export"),))
        raw=router_context_json(state,masker_for(["LabNetwork"]))
        for value in ("LabNetwork","12:34:56:78:9a:bc","do-not-export"):
            self.assertNotIn(value,raw)
        self.assertIsInstance(json.loads(raw),dict)

    def test_zip_has_parseable_device_information_and_index(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"log.zip"
            export_logs(p,"router",[],router_context=router_context_json(snapshot(),Masker()))
            with zipfile.ZipFile(p) as archive:
                self.assertEqual(archive.testzip(),None)
                data=json.loads(archive.read("router-info.json"))
                self.assertEqual(data["device"]["version"],"23.05.5")
                self.assertEqual(json.loads(archive.read("diagnostic-index.json"))["router_information"],"router-info.json")

    def test_export_boundary_removes_unknown_and_secret_fields(self):
        raw=json.dumps({"schema_version":1,"connection_state":"connected",
            "password":"outer-secret","dependencies":[{"feature":"sftp","state":"missing","missing_packages":["openssh-sftp-server"]}],"device":{"model":"AX6088","hostname":"private-host",
            "password":"inner-secret","version":"password=hidden-secret"}})
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"log.zip";export_logs(p,"router",[],router_context=raw)
            with zipfile.ZipFile(p) as archive:
                data=archive.read("router-info.json").decode("utf-8")
                for value in ("outer-secret","inner-secret","hidden-secret","private-host"):
                    self.assertNotIn(value,data)
                self.assertEqual(json.loads(data)["device"]["model"],"AX6088")
                self.assertEqual(json.loads(data)["dependencies"][0]["missing_packages"],["openssh-sftp-server"])

    def test_other_panels_do_not_receive_router_information(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"log.zip";export_logs(p,"download",[])
            with zipfile.ZipFile(p) as archive:self.assertNotIn("router-info.json",archive.namelist())

    def test_context_budget_failure_preserves_existing_zip(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"log.zip";p.write_bytes(b"existing")
            with self.assertRaises(ValueError):
                export_logs(p,"router",[],router_context=json.dumps({"large":"x"*65536}))
            self.assertEqual(p.read_bytes(),b"existing")
            self.assertEqual(list(Path(directory).glob("*.part")),[])

    def test_model_is_read_from_actual_system_marker(self):
        device=OpenWrtDeviceProbe._parse("__WINBOX_MODEL__=AX6088\nDISTRIB_RELEASE='23.05.5'","","")
        self.assertEqual(device.model,"AX6088")
        self.assertEqual(OpenWrtDeviceProbe._parse("","","").model,"")


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_export_button_freezes_current_device_before_background_and_clear(self):
        owner=QWidget();owner.display_privacy=DisplayPrivacy(owner)
        service=LogExportService(owner)
        owner.runtime=NS(log_export_service=service,_exiting=False)
        current=[snapshot()]
        panel=InfoPanel(owner,export_context_provider=lambda masker:router_context_json(current[0],masker))
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"export.zip"
            with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName",return_value=(str(p),"")),patch(
                    "modules.common_widgets.common_dialogs.MessageDialog"):
                panel._export_logs()
                current[0]=snapshot("24.10.6");panel.clear()
                deadline=time.monotonic()+5
                while service.active and time.monotonic()<deadline:
                    self.app.processEvents();time.sleep(.005)
            self.assertFalse(service.active)
            with zipfile.ZipFile(p) as archive:
                self.assertEqual(json.loads(archive.read("router-info.json"))["device"]["version"],"23.05.5")
        owner.deleteLater();self.app.processEvents()

    def test_login_panel_shows_reported_model_and_unknown_fallback(self):
        from modules.main_pages.packet_capture.openwrt.device_status_panel import DeviceStatusPanel
        panel=DeviceStatusPanel()
        panel.apply_snapshot(snapshot())
        self.assertIn("设备型号：AX6088",panel.value_label.text())
        panel.apply_snapshot(replace(snapshot(),device=replace(snapshot().device,model="")))
        self.assertIn("设备型号：未知",panel.value_label.text())
        panel.deleteLater();self.app.processEvents()

    def test_router_factory_always_attaches_current_context_provider(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage
        owner=NS(light_theme=False,scale_manager=None,_save_info_font_delta=None,_router_export_context=lambda masker:"context")
        with patch("modules.main_pages.packet_capture_page.InfoPanel") as panel:
            for category in ("router login","signal","capture","files"):
                PacketCapturePage._create_info_panel(owner,0,"","",category)
                self.assertIs(panel.call_args.kwargs["export_context_provider"],owner._router_export_context)

    def test_provider_failure_leaves_export_idle_and_button_enabled(self):
        owner=QWidget();service=LogExportService(owner)
        owner.runtime=NS(log_export_service=service,_exiting=False)
        def fail(masker):raise ValueError("fixture")
        panel=InfoPanel(owner,export_context_provider=fail)
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName",return_value=("unused.zip","")),patch(
                "modules.common_widgets.common_dialogs.MessageDialog"):
            panel._export_logs()
        self.assertFalse(service.active)
        self.assertIsNone(panel._export_service)
        self.assertTrue(panel.export_btn.isEnabled())
        owner.deleteLater();self.app.processEvents()


if __name__=="__main__":unittest.main()
