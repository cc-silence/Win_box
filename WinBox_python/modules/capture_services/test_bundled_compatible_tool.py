"""静态兼容工具的架构、来源、接口与安装事务回归。"""
import hashlib
import re
import struct
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from . import test_router_management as fixtures
from .openwrt import bundled_compatible_tool as module
from .openwrt.compatible_tool import CompatibleToolInstaller


def elf(machine=183,segment=1):
    value=bytearray(152)
    value[:16]=b"\x7fELF\x02\x01\x01"+b"\0"*9
    struct.pack_into("<HHI",value,16,2,machine,1)
    struct.pack_into("<Q",value,32,64)
    struct.pack_into("<HHH",value,52,64,56,1)
    struct.pack_into("<IIQQQQQQ",value,64,segment,5,0,0,0,len(value),len(value),4096)
    return bytes(value)


class BundledTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.diagnostic_root=Path(self.temp.name)/"capture-work"
        self.diagnostic_root.mkdir()
        root_patch=patch("modules.capture_services.openwrt.workspace.local_session_root",return_value=self.diagnostic_root)
        root_patch.start();self.addCleanup(root_patch.stop)
        self.path=Path(self.temp.name)/"hcxdumptool"
        self.binary=elf()
        self.path.write_bytes(self.binary)
        self.tool=module.BundledTool(self.path,size=len(self.binary),sha256=hashlib.sha256(self.binary).hexdigest())
        self.device=NS(version="23.05.5",target="mediatek/filogic",package_architecture="aarch64_cortex-a53",
            package_manager="opkg",kernel_version="5.15.167")
        self.row=" 0 65 001122334455 0066778899aa + wlan0 mt76 (NETLINK)\n"

    def test_static_aarch64_accepted(self):
        self.assertEqual(self.tool.read(),self.binary)

    def test_wrong_processor_rejected(self):
        with self.assertRaises(ValueError):module.validate_static_elf(elf(machine=62))

    def test_dynamic_loader_rejected(self):
        with self.assertRaises(ValueError):module.validate_static_elf(elf(segment=3))

    def test_truncated_segment_rejected(self):
        with self.assertRaises(ValueError):module.validate_static_elf(self.binary[:-1])

    def test_changed_file_rejected(self):
        self.path.write_bytes(b"wrong")
        with self.assertRaises(ValueError):self.tool.read()

    def test_profile_match_is_exact(self):
        with patch.object(module,"DIRECTORY",self.path.parent),patch.object(module,"BINARY_SHA256",self.tool.sha256):
            self.assertEqual(module.match_bundled_tool(self.device).read(),self.binary)
            for field,value in (("target","ipq807x/generic"),("version","24.10.6"),
                    ("package_architecture","mips_24kc")):
                changed=NS(**vars(self.device));setattr(changed,field,value)
                self.assertIsNone(module.match_bundled_tool(changed))

    def test_unknown_kernel_rejected(self):
        self.device.kernel_version=""
        with self.assertRaises(ValueError):module.match_bundled_tool(self.device)

    def test_matching_device_missing_resource_does_not_offer_624(self):
        self.path.unlink()
        with patch.object(module,"DIRECTORY",self.path.parent):
            with self.assertRaises(ValueError):module.match_bundled_tool(self.device)

    def test_interface_read_is_bounded_and_not_active(self):
        runner=Mock();runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=0,stdout=self.row,stderr="")
        module.verify_modern_interface_api(runner,"/fixture",Event())
        self.assertTrue(runner.run.call_args.args[1].endswith(" -L"))
        self.assertEqual(runner.run.call_args.kwargs["output_limit"],128*1024)

    def test_interface_option_matches_bundled_upstream_source(self):
        import tarfile
        with tarfile.open(module.DIRECTORY/'upstream-source.tar.gz','r:gz') as archive:
            source=next(member for member in archive.getmembers() if member.name.endswith('/hcxdumptool.c'))
            code=archive.extractfile(source).read().decode('utf-8')
            header=next(member for member in archive.getmembers() if member.name.endswith('/include/hcxdumptool.h'))
            definitions=archive.extractfile(header).read().decode('utf-8')
        options=re.search(r'short_options\s*=\s*"([^"]+)"',code).group(1)
        self.assertIn('L',options)
        self.assertNotIn('L:',options)
        self.assertIn('I:',options)
        self.assertTrue(re.search(r"#define\s+HCX_SHOW_INTERFACE_LIST\s+'L'",definitions))
        self.assertTrue(re.search(r"case\s+HCX_SHOW_INTERFACE_LIST\s*:",code))
        self.assertIn('show_interfacelist()',code)

    def test_failed_interface_output_is_saved_separately(self):
        runner=Mock()
        runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=1,stdout='fixture output',stderr='api failed')
        with patch('modules.capture_services.openwrt.workspace.local_session_root',return_value=Path(self.temp.name)):
            with self.assertRaises(ValueError) as caught:
                module.verify_modern_interface_api(runner,'/fixture',Event())
        paths=list(Path(self.temp.name).glob('*/compatible-wireless-diag.txt'))
        self.assertEqual(len(paths),1)
        text=paths[0].read_text(encoding='utf-8')
        self.assertIn('exit_code: 1',text)
        self.assertIn('api failed',text)
        self.assertNotIn('api failed',str(caught.exception))
        self.assertIn(str(paths[0].parent),str(caught.exception))

    def test_diagnostic_is_associated_and_exported_redacted(self):
        import json,zipfile
        from modules.main_pages.info_panel import InfoPanel
        from modules.log_services import DiagnosticReferences,export_logs
        runner=Mock()
        runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=1,
            stdout='001122334455 fixture output',stderr='api failed')
        with self.assertRaises(ValueError) as caught:
            module.verify_modern_interface_api(runner,'/fixture',Event())
        refs=DiagnosticReferences()
        panel=NS(add_diagnostic_reference=refs.add)
        InfoPanel._register_session_reference(panel,str(caught.exception))
        references,omitted=refs.snapshot()
        self.assertEqual(len(references),1)
        destination=Path(self.temp.name)/'logs.zip'
        with patch('modules.config_manager.CAPTURE_WORK_DIR',self.diagnostic_root):
            result=export_logs(destination,'router',[(str(caught.exception),'error')],
                references=references,omitted=omitted)
        self.assertEqual(result['diagnostics_included'],1)
        with zipfile.ZipFile(destination) as archive:
            self.assertIsNone(archive.testzip())
            index=json.loads(archive.read('diagnostic-index.json'))
            data=archive.read(index['attachments'][0]['file']).decode('utf-8')
            self.assertIn('api failed',data)
            self.assertNotIn('001122334455',data)

    def test_cancelled_check_does_not_save_failure(self):
        runner=Mock()
        runner.run.return_value=NS(cancelled=True,timed_out=False,exit_code=-1,stdout='',stderr='')
        with self.assertRaises(InterruptedError):
            module.verify_modern_interface_api(runner,'/fixture',Event())
        self.assertEqual(list(self.diagnostic_root.iterdir()),[])

    def test_timeout_preserves_output_and_timeout_type(self):
        from .openwrt.command_runner import CommandExecutionTimeout
        runner=Mock()
        runner.run.return_value=NS(cancelled=False,timed_out=True,exit_code=-1,
            stdout='partial output',stderr='',command_name='compatible_interface_api')
        with self.assertRaises(CommandExecutionTimeout):
            module.verify_modern_interface_api(runner,'/fixture',Event())
        files=list(self.diagnostic_root.glob('*/compatible-wireless-diag.txt'))
        self.assertEqual(len(files),1)
        self.assertIn('partial output',files[0].read_text(encoding='utf-8'))

    def test_diagnostic_write_failure_preserves_first_error(self):
        runner=Mock()
        runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=1,stdout='',stderr='')
        with patch('modules.capture_services.openwrt.workspace.local_session_root',side_effect=OSError('disk full')):
            with self.assertRaises(ValueError):
                module.verify_modern_interface_api(runner,'/fixture',Event())

    def test_empty_interface_list_does_not_claim_ready(self):
        runner=Mock();runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=0,stdout="available wlan devices:",stderr="")
        with self.assertRaises(ValueError):module.verify_modern_interface_api(runner,"/fixture",Event())

    def fixture(self):
        value=fixtures.InstallationEdges();value.setUp()
        current=value.installer.candidate
        value.installer.candidate=(current[0],self.tool,current[2],current[3])
        value.runner.run.side_effect=lambda stage,*a,**kw:NS(cancelled=False,timed_out=False,exit_code=0,
            stdout=self.row if stage=="compatible_interface_api" else "65536",stderr="")
        return value

    def test_install_does_not_download_or_change_system_libraries(self):
        value=self.fixture()
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_bytes") as fetch,patch(
                "modules.capture_services.openwrt.compatible_tool.read_hcx_capabilities",return_value=Mock(version="6.3.4")):
            result=value.installer.install(Event())
        fetch.assert_not_called()
        self.assertEqual(value.ssh.fs.files["/old"],b"original")
        self.assertEqual(value.backend.pmkid_capture.tool_selection,(value.ssh._client,result["path"]))
        self.assertFalse(any("opkg" in call.args[1] for call in value.runner.run.call_args_list))

    def test_failed_interface_api_preserves_previous_selection(self):
        value=self.fixture()
        value.runner.run.side_effect=lambda stage,*a,**kw:NS(cancelled=False,timed_out=False,
            exit_code=1 if stage=="compatible_interface_api" else 0,stdout="65536",stderr="api failed")
        with patch("modules.capture_services.openwrt.compatible_tool.read_hcx_capabilities",return_value=Mock(version="6.3.4")):
            with self.assertRaises(ValueError):value.installer.install(Event())
        self.assertEqual(value.backend.pmkid_capture.tool_selection,value.old)
        self.assertEqual(value.ssh.fs.files,{"/old":b"original"})

    def test_actual_resource_is_static_and_matches_current_profile(self):
        tool=module.match_bundled_tool(self.device)
        self.assertEqual(tool.version,"6.3.4-winbox-static1")
        self.assertEqual(tool.sha256,module.BINARY_SHA256)
        module.validate_static_elf(tool.read())

    def test_current_profile_prefers_newer_bundle_without_reading_old_feed(self):
        backend=NS(snapshot=NS(device=self.device),ssh_client=NS(_client=object(),host_fingerprint="fixture"))
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_index") as fetch:
            result=CompatibleToolInstaller(backend).check(Event())
        fetch.assert_not_called()
        self.assertEqual(result["version"],"6.3.4-winbox-static1")
        self.assertIn("6.3.4",result["source"])

    def test_legacy_is_rejected_before_radio_takeover(self):
        from .backends.openwrt_backend import OpenWrtCaptureBackend
        from .openwrt.models import OpenWrtDeviceInfo
        from .openwrt.hcx_capabilities import HcxCompatibilityError
        backend=OpenWrtCaptureBackend()
        backend.ssh_client=NS(connected=True)
        backend.snapshot=replace(backend.snapshot,device=OpenWrtDeviceInfo(**vars(self.device)))
        backend.pmkid_capture=Mock()
        backend.pmkid_capture.prepare.return_value=NS(capabilities=NS(version="6.2.4"))
        backend.radio_session=Mock()
        backend._maybe_takeover=Mock()
        with self.assertRaises(HcxCompatibilityError):
            backend.capture_pmkid("fixture",dict(mode="global",pmkid_active_beacon=False,
                resolved_output_dir=self.temp.name),(),Event())
        backend._maybe_takeover.assert_not_called()
        backend.radio_session.create.assert_not_called()

    def test_modern_version_does_not_require_upgrade(self):
        module.require_preferred_tool(self.device,"6.3.4")

    def test_other_profile_does_not_reject_legacy_by_guess(self):
        self.device.target="ipq807x/generic"
        module.require_preferred_tool(self.device,"6.2.4")
