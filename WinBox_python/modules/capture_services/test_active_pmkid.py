"""主动请求的目标范围、发送参数和被动自检离线回归。"""
import tempfile
import unittest
from pathlib import Path,PurePosixPath
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from .openwrt.hcx_filter import capture_filter,filter_text
from .openwrt.hcx_capabilities import HcxCompatibilityError,read_hcx_capabilities
from .openwrt.pmkid_capture import OpenWrtPmkidCapture
from .test_hcx_filter import AP,OTHER,STA,frame,evaluate
from .test_hcx_capabilities import HELP_634,response


def management(fc=0xb0,ap=AP,sender=None,sequence=2,status=0,flags=0):
    data=bytearray(frame(fc,flags,ap=ap))
    data[18:24]=bytes.fromhex((sender or ap).replace(":",""))
    body=(bytes(2)+sequence.to_bytes(2,"little")+status.to_bytes(2,"little")
          if fc==0xb0 else bytes(2)+status.to_bytes(2,"little")+bytes(2))
    return bytes(data[:32])+body


class ActiveFilterTests(unittest.TestCase):
    def setUp(self):
        self.code=capture_filter((AP,),active_request=True)

    def test_auth_success_and_association_from_selected_ap(self):
        for fc in (0xb0,0x10):
            self.assertTrue(evaluate(self.code,management(fc)))

    def test_outside_ap_or_mismatched_sender_is_rejected(self):
        for fc in (0xb0,0x10,0x80,0x50):
            self.assertFalse(evaluate(self.code,management(fc,ap=OTHER)))
            self.assertFalse(evaluate(self.code,management(fc,sender=OTHER)))

    def test_client_requests_failed_and_truncated_responses_rejected(self):
        for value in (management(sequence=1),management(status=1),management()[:-1],
                      management(0x10,status=1),management(0x10)[:-1]):
            self.assertFalse(evaluate(self.code,value))
        for fc in (0x00,0x20,0x30,0x40,0xc0,0xa0,0xd0):
            self.assertFalse(evaluate(self.code,management(fc)))

    def test_fragments_privacy_order_and_ds_misuse_rejected(self):
        for flags in (1,2,3,4,0x40,0x80):
            self.assertFalse(evaluate(self.code,management(flags=flags)))
        fragmented=bytearray(management());fragmented[30]=1
        self.assertFalse(evaluate(self.code,fragmented))

    def test_passive_filter_still_rejects_authentication(self):
        self.assertFalse(evaluate(capture_filter((AP,)),management()))
        for ds in (1,2):
            self.assertTrue(evaluate(self.code,frame(0x08,ds,ap=AP)))
            self.assertFalse(evaluate(self.code,frame(0x08,ds,ap=OTHER)))

    def test_empty_legacy_and_mixed_request_modes_rejected(self):
        for kwargs in (dict(),dict(legacy_624=True),dict(collect_requests=True)):
            with self.assertRaises(ValueError):
                capture_filter(() if not kwargs else (AP,),active_request=True,**kwargs)

    def test_full_target_budget_valid_and_last_target_is_matched(self):
        targets=tuple("02:10:20:30:40:%02x"%i for i in range(32))
        code=capture_filter(targets,active_request=True)
        self.assertTrue(evaluate(code,management(ap=targets[-1])))
        self.assertFalse(evaluate(code,management(ap="02:10:20:30:40:fe")))
        self.assertLess(len(code),4096)


class ActivePlanTests(unittest.TestCase):
    def setUp(self):
        self.runner=Mock();self.runner.run.return_value=response(HELP_634)
        self.event=Event()
        self.capture=OpenWrtPmkidCapture(self.runner,Mock())

    def test_active_requires_actual_supported_flags(self):
        capability=read_hcx_capabilities(self.runner)
        flags=capability.capture_options("2.4G",True,True,"fixture.bpf")
        for value in ("--disable_deauthentication","--disable_reassociation","--disable_proberequest","--disable_beacon","--attemptclientmax"):
            from dataclasses import replace
            with self.subTest(option=value),self.assertRaises(HcxCompatibilityError):
                replace(capability,options=capability.options-{value}).capture_options("2.4G",True,True,"fixture.bpf")
        self.assertNotIn("-A",flags)
        self.assertNotIn("-F",flags)

    def test_active_global_rejected_before_any_command(self):
        with self.assertRaises(HcxCompatibilityError):
            self.capture.prepare("2.4G",True,(),session_id="fixture")
        # prepare reads help only; no interface or process is created.
        self.capture.process_manager.start.assert_not_called()

    def test_connection_changed_during_probe_never_starts_capture(self):
        plan=self.capture.prepare("2.4G",True,(AP,),session_id="fixture")
        self.capture._verify_monitor=Mock()
        self.capture._probe_startup=Mock(side_effect=lambda *a,**k:
            setattr(self.runner.ssh_client,"_client",object()))
        with tempfile.TemporaryDirectory() as folder:
            workspace=NS(local_dir=Path(folder),remote_dir="/fixture")
            with self.assertRaises(HcxCompatibilityError):
                self.capture.capture(workspace,"fixture","fixture",5,(AP,),Mock(),self.event,
                                     active_beacon=True,idle_timeout=0,command_options=plan)
        self.capture.process_manager.start.assert_not_called()

    def test_main_plan_and_probe_bpf_are_separate(self):
        plan=self.capture.prepare("2.4G",True,(AP,),session_id="fixture")
        process=self.capture.process_manager
        process.is_running.return_value=True
        self.capture._verify_monitor=Mock()
        self.capture._probe_startup=Mock()
        self.capture._all_filtered_done=Mock(return_value=False)
        self.runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=0,stdout="100",stderr="")
        now=[0.]
        clock=NS(monotonic=lambda:now[0],sleep=lambda n:now.__setitem__(0,now[0]+n))
        with tempfile.TemporaryDirectory() as folder:
            workspace=NS(local_dir=Path(folder),remote_dir="/fixture")
            manager=Mock()
            with patch("modules.capture_services.openwrt.pmkid_capture.time",clock):
                self.capture.capture(workspace,"fixture","fixture",5,(AP,),manager,self.event,
                                     active_beacon=True,idle_timeout=0,command_options=plan)
            probe=self.capture._probe_startup.call_args.kwargs["command_options"]
            self.assertIn("--attemptapmax=0",probe)
            self.assertIn("--bpf=/fixture/startup.bpf",probe)
            command=process.start.call_args.args[1]
            self.assertIn("--attemptapmax=3",command)
            self.assertIn("--bpf=/fixture/capture.bpf",command)
            self.assertNotEqual((Path(folder)/"capture.bpf").read_text(),
                                (Path(folder)/"startup.bpf").read_text())
            manager.upload_atomic.assert_any_call(Path(folder)/"capture.bpf",PurePosixPath("/fixture/capture.bpf"),self.event)


class ActiveScopeTests(unittest.TestCase):
    def test_service_rejects_stale_selection_before_task_slot(self):
        from .capture_service import CaptureService
        from .openwrt.models import OpenWrtConnectionState
        backend=NS(snapshot=NS(connection_state=OpenWrtConnectionState.CONNECTED,
                              access_points=(NS(bssid=AP,selected=False),)))
        service=NS(_shutting_down=False,task_controller=NS(busy=False,begin=Mock()),
                   openwrt_backend=backend,messageGenerated=Mock())
        result=CaptureService.capture_openwrt_pmkid_async(
            service,dict(mode="filter",pmkid_active_beacon=True),(AP,))
        self.assertFalse(result)
        service.task_controller.begin.assert_not_called()
        service.messageGenerated.emit.assert_called_once()

    def page(self):
        service=Mock()
        service.openwrt_snapshot=NS(connection_state=NS(value="connected"),
            access_points=(NS(bssid=AP,ssid="authorized fixture",selected=True),
                           NS(bssid=OTHER,ssid="outside fixture",selected=False)))
        service._masked_target.side_effect=lambda ssid,bssid:ssid
        return NS(capture_service=service,openwrt_tab=Mock(),info_panel=Mock(),
                  _require_feature_dependencies=Mock(return_value=False),
                  _pmkid_takeover_need=Mock(return_value={"needed":False}),
                  _blocked_by_same_band=Mock(return_value=False))

    def test_active_confirmation_names_only_selected_targets_and_cancel_blocks(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage
        for accepted in (False,True):
            page=self.page()
            page.openwrt_tab.connection_settings.return_value=dict(
                mode="filter",band="2.4G",pmkid_active_beacon=True,output_dir="fixture")
            with patch("modules.main_pages.packet_capture_page.ConfirmDialog") as dialog,patch(
                "modules.main_pages.packet_capture_page.CaptureSettingsManager.normalized_output_dir",
                return_value=Path("fixture")):
                dialog.Accepted=1
                dialog.return_value.exec.return_value=int(accepted)
                PacketCapturePage._start_openwrt_pmkid(page)
                body=dialog.call_args.args[1]
            self.assertIn("authorized fixture",body)
            self.assertNotIn("outside fixture",body)
            if accepted:
                self.assertEqual(page.capture_service.capture_openwrt_pmkid_async.call_args.args[1],(AP,))
            else:
                page.capture_service.capture_openwrt_pmkid_async.assert_not_called()

    def test_required_active_options_are_in_real_bundled_source(self):
        import tarfile,re
        from .openwrt.bundled_compatible_tool import DIRECTORY
        with tarfile.open(DIRECTORY/"upstream-source.tar.gz") as archive:
            source=next(m for m in archive.getmembers() if m.name.endswith("/hcxdumptool.c"))
            code=archive.extractfile(source).read().decode("utf-8")
        for name in ("disable_deauthentication","disable_proberequest",
                     "disable_reassociation","disable_beacon","attemptapmax","attemptclientmax"):
            self.assertTrue(re.search(r'\{"'+name+r'"\s*,',code),name)
        self.assertIn("associationflag == true",code)
        self.assertIn("send_80211_authenticationrequest()",code)
        self.assertIn("send_80211_associationrequest(i)",code)
