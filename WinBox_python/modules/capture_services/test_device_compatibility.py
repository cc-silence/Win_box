"""多型号设备信息与能力回归；合成档案不代表真机验收。"""
import json
import unittest
from dataclasses import replace
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock

from modules.capture_services.openwrt.device_identity import (
    BOARD_BEGIN,BOARD_END,ARCH_BEGIN,ARCH_END,PHY_MARKER,
    board_identity,package_architecture,parse_phy_capabilities,writable_storage_mb,
)
from modules.capture_services.openwrt.device_probe import OpenWrtDeviceProbe,_parse_supported_modes
from modules.capture_services.openwrt.models import OpenWrtDeviceInfo,OpenWrtRadioInfo,OpenWrtSessionSnapshot,OpenWrtConnectionState


def board_text(payload):
    return BOARD_BEGIN+'\n'+json.dumps(payload)+'\n'+BOARD_END+'\n'


def board(model='Reported router',arch='mipsel_24kc'):
    return dict(model=model,board_name='vendor,reported-board',hostname='fixture',kernel='6.6.1',
                release=dict(distribution='OpenWrt',version='24.10.6',revision='r-fixture',target='ramips/mt7621',architecture=arch))


def response(text='',exit_code=0,**extra):
    return NS(stdout=text,stderr='',exit_code=exit_code,cancelled=extra.get('cancelled',False),timed_out=extra.get('timed_out',False))


class IdentityFallbackTests(unittest.TestCase):
    def test_reported_model_names_do_not_change_identity_rules(self):
        # These are reported labels only; no hardware/driver support is inferred.
        names=('XDR6088','N60 Pro','Redmi AX6000','NETGEAR R6220','NETGEAR R8000',
               'Xiaomi AC2100','Redmi AC2100','Mi Router 3 Pro','JCG Q30','Redmi AX6S',
               'ASR 3000','DomyWiFi DW33D','Mi Router AX9000')
        for model in names:
            with self.subTest(model=model):
                device=OpenWrtDeviceProbe._parse(board_text(board(model)),'','')
                self.assertEqual(device.model,model)
                self.assertEqual(device.package_architecture,'mipsel_24kc')
                self.assertEqual(device.board_name,'vendor,reported-board')
                self.assertEqual(device.distribution,'OpenWrt')

    def test_release_file_remains_primary_and_board_fills_gaps(self):
        system="DISTRIB_RELEASE='23.05.5'\nDISTRIB_TARGET='mediatek/filogic'\nDISTRIB_ARCH='aarch64_cortex-a53'\n__WINBOX_MODEL__=Actual model\n"+board_text(board())
        device=OpenWrtDeviceProbe._parse(system,'','')
        self.assertEqual((device.version,device.target,device.package_architecture,device.model),('23.05.5','mediatek/filogic','aarch64_cortex-a53','Actual model'))
        self.assertEqual(device.kernel_version,'6.6.1')

    def test_no_architecture_guessed_from_model_or_cpu(self):
        device=OpenWrtDeviceProbe._parse('__WINBOX_MODEL__=R8000\n__WINBOX_UNAME__=armv7l\n','','')
        self.assertEqual(device.package_architecture,'')

    def test_both_mips_endiannesses_and_arm_abis_preserved(self):
        for arch in ('mips_24kc','mipsel_24kc','arm_cortex-a9','aarch64_cortex-a53'):
            self.assertEqual(OpenWrtDeviceProbe._parse(board_text(board(arch=arch)),'','').package_architecture,arch)

    def test_opkg_arch_priority_and_apk_explicit_arch(self):
        for payload,expected in [('arch all 1\narch noarch 1\narch mips_24kc 10','mips_24kc'),
                                 ('arch all 1\narch mipsel_24kc 10','mipsel_24kc'),
                                 ('aarch64_cortex-a53','aarch64_cortex-a53'),
                                 ('arch arm_a 10\narch arm_b 10',''),('all\nnoarch','')]:
            self.assertEqual(package_architecture(ARCH_BEGIN+'\n'+payload+'\n'+ARCH_END+'\n'),expected)

    def test_invalid_or_sensitive_board_fields_not_copied(self):
        value=board();value.update(password='secret',model='bad\nmodel',board_name=123)
        result=board_identity(board_text(value))
        self.assertNotIn('password',result);self.assertNotIn('model',result);self.assertNotIn('board_name',result)
        for payload in ('[]','broken','x'*65537):
            self.assertEqual(board_identity(BOARD_BEGIN+'\n'+payload+'\n'+BOARD_END),{})

    def test_overlay_is_used_instead_of_readonly_root(self):
        text='/dev/root 4096 4096 0 100% /\n/dev/ubi0_1 131072 65536 65536 50% /overlay\n'
        self.assertEqual(writable_storage_mb(text),64)
        self.assertEqual(writable_storage_mb('/dev/root 4096 1024 3072 25% /'),3)
        self.assertIsNone(writable_storage_mb('Filesystem 1K-blocks Used Available Use% Mounted on'))


class RadioCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.iw='phy#7\n Interface ap24\n channel 1 (2412 MHz)\nphy#2\n Interface ap5a\n channel 36 (5180 MHz)\nphy#4\n Interface ap5b\n channel 149 (5745 MHz)\n'
        status={name:{'interfaces':[{'ifname':iface}]} for name,iface in [('wifi_main','ap24'),('radio8','ap5a'),('radio1','ap5b')]}
        self.wireless='__WINBOX_SNAP_WIFISTATUS__\n'+json.dumps(status)+'\n__WINBOX_IWDEV__\n'+self.iw
        self.device=OpenWrtDeviceProbe._parse(board_text(board()),self.wireless,'')
        self.capabilities=''.join(PHY_MARKER+phy+'\nSupported interface modes:\n * '+mode+'\nBand 1:\n__WINBOX_DRIVER__='+driver+'\n'
            for phy,mode,driver in [('phy7','monitor','mt76'),('phy2','AP','brcmfmac'),('phy4','monitor','ath10k_pci')])

    def test_three_phys_are_enriched_by_runtime_ownership_not_number(self):
        runner=Mock();runner.run.return_value=response(self.capabilities)
        device=OpenWrtDeviceProbe(runner)._with_radio_capabilities(self.device,self.wireless,Event())
        rows={r.name:r for r in device.radios}
        self.assertEqual(rows['wifi_main'].driver,'mt76');self.assertIs(rows['wifi_main'].monitor_supported,True)
        self.assertEqual(rows['radio8'].driver,'brcmfmac');self.assertIs(rows['radio8'].monitor_supported,False)
        self.assertEqual(rows['radio1'].driver,'ath10k_pci')
        runner.run.assert_called_once();self.assertEqual(runner.run.call_args.args[0],'wireless_capabilities')

    def test_optional_probe_timeout_nonzero_or_exception_keeps_unknown(self):
        runner=Mock()
        for result in (response('',timed_out=True),response('',exit_code=1)):
            runner.run.return_value=result
            device=OpenWrtDeviceProbe(runner)._with_radio_capabilities(self.device,self.wireless,Event())
            self.assertTrue(all(r.monitor_supported is None for r in device.radios))
        runner.run.side_effect=OSError('fixture')
        self.assertEqual(OpenWrtDeviceProbe(runner)._with_radio_capabilities(self.device,self.wireless,Event()),self.device)

    def test_capability_cancel_propagates(self):
        runner=Mock();runner.run.return_value=response('',cancelled=True)
        with self.assertRaises(InterruptedError):OpenWrtDeviceProbe(runner)._with_radio_capabilities(self.device,self.wireless,Event())

    def test_missing_mapping_does_not_guess_capability_or_run_command(self):
        runner=Mock()
        self.assertEqual(OpenWrtDeviceProbe(runner)._with_radio_capabilities(self.device,'',Event()),self.device)
        runner.run.assert_not_called()

    def test_duplicate_or_unrecognized_phy_blocks_are_not_trusted(self):
        for text in (PHY_MARKER+'phy1\n'+PHY_MARKER+'phy1\n',PHY_MARKER+'bad;command\n','x'*524289):
            self.assertEqual(parse_phy_capabilities(text,_parse_supported_modes),{})

    def test_unknown_mode_does_not_become_supported(self):
        result=parse_phy_capabilities(PHY_MARKER+'phy1\n__WINBOX_DRIVER__=brcmfmac\n',_parse_supported_modes)
        self.assertIsNone(result['phy1']['monitor'])


from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication
from modules.display_privacy import Masker
from modules.log_services import export_logs
from modules.capture_services.openwrt.diagnostic_context import router_context_json
from modules.main_pages.packet_capture.openwrt.device_status_panel import DeviceStatusPanel


class DeviceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_snapshot_uses_board_json_when_release_file_is_missing(self):
        payload=board('Reported device')
        def run(name,command,**kwargs):
            if name=='system_info':return response(board_text(payload)+'__WINBOX_PACKAGE_MANAGER__=opkg\n')
            if name=='wireless_tools':return response('MISSING')
            if name=='storage_info':
                self.assertIn('|| df -k /',command)
                return response('/dev/ubi0_1 131072 65536 65536 50% /overlay\n')
            return response()
        runner=NS(run=Mock(side_effect=run))
        result=OpenWrtDeviceProbe(runner).probe(Event())
        self.assertEqual((result.model,result.version,result.target,result.package_architecture),('Reported device','24.10.6','ramips/mt7621','mipsel_24kc'))
        self.assertEqual(result.free_storage_mb,64)

    def test_unknown_package_manager_or_arch_does_not_disable_shell_device_probe(self):
        payload=board();del payload['release']['architecture']
        def run(name,command,**kwargs):
            if name=='system_info':return response(board_text(payload)+'__WINBOX_PACKAGE_MANAGER__=unknown\n')
            if name=='wireless_tools':return response('MISSING')
            return response()
        result=OpenWrtDeviceProbe(NS(run=Mock(side_effect=run))).probe(Event())
        self.assertEqual(result.package_architecture,'')
        self.assertEqual(result.package_manager,'unknown')

    def test_export_contains_safe_hardware_identity_and_actual_capability(self):
        state=OpenWrtSessionSnapshot(connection_state=OpenWrtConnectionState.CONNECTED,
            device=OpenWrtDeviceInfo(model='Reported model',board_name='vendor,board',distribution='OpenWrt',
                hostname='private-host',radios=(OpenWrtRadioInfo('radio0',driver='brcmfmac',monitor_supported=False),)))
        with TemporaryDirectory() as directory:
            path=Path(directory)/'logs.zip'
            export_logs(path,'router',[],router_context=router_context_json(state,Masker()))
            with ZipFile(path) as archive:
                value=json.loads(archive.read('router-info.json'))['device']
        self.assertEqual(value['board_name'],'vendor,board')
        self.assertEqual(value['distribution'],'OpenWrt')
        self.assertEqual(value['radios'][0]['driver'],'brcmfmac')
        self.assertIs(value['radios'][0]['monitor_supported'],False)
        self.assertNotIn('hostname',value)

    def test_device_panel_plain_text_capabilities_two_themes_four_scales(self):
        state=OpenWrtSessionSnapshot(connection_state=OpenWrtConnectionState.CONNECTED,
            device=OpenWrtDeviceInfo(model='<b>reported</b>',board_name='vendor,board',distribution='OpenWrt',
                radios=(OpenWrtRadioInfo('radio0',driver='brcmfmac',free=True,monitor_supported=False),
                        OpenWrtRadioInfo('radio1',driver='mt76',monitor_supported=True),
                        OpenWrtRadioInfo('radio2',monitor_supported=None))))
        panel=DeviceStatusPanel()
        try:
            for theme in ('light','dark'):
                for scale in (1,1.25,1.5,1.75):
                    from modules.main_pages.base_page_styles import inject_font_points, font_family
                    template=(Path(__file__).resolve().parents[2]/'themes/page_partials'/('packet_capture_'+theme+'.qss')).read_text(encoding='utf-8')
                    qss=inject_font_points(template,12*scale,10*scale,9*scale,None).replace('__FONT_FAMILY__',font_family(None))
                    panel.setStyleSheet(qss)
                    panel.setProperty('light_theme',theme=='light')
                    font=QFont(panel.font());font.setPointSizeF(9*scale);panel.setFont(font)
                    panel.resize(int(380*scale),int(900*scale));panel.apply_snapshot(state)
                    panel.show();self.app.processEvents()
                    self.assertEqual(panel.value_label.textFormat(),Qt.PlainText)
                    self.assertIn('brcmfmac',panel.value_label.text())
                    self.assertIn('vendor,board',panel.value_label.text())
                    self.assertFalse(panel.grab().isNull())
                    expected='#52627a' if theme=='light' else '#aeb8c6'
                    self.assertEqual(panel.value_label.palette().color(panel.value_label.foregroundRole()).name(),expected)
        finally:panel.deleteLater();self.app.processEvents()


class WirelessStatusShapeTests(unittest.TestCase):
    def test_nonstandard_interface_shape_stays_unknown_instead_of_crashing_login(self):
        from modules.capture_services.openwrt.radio_identity import status_radio_ifnames,radio_phy_mapping
        for interfaces in (None,{},123,'invalid',True):
            text='__WINBOX_SNAP_WIFISTATUS__\n'+json.dumps({'radio0':{'interfaces':interfaces}})
            rows=status_radio_ifnames(text)
            self.assertEqual(rows,{'radio0':set()})
            self.assertEqual(radio_phy_mapping(rows,{'phy0':('ap0',)}),{})

    def test_mixed_bad_entries_do_not_hide_valid_interface(self):
        from modules.capture_services.openwrt.radio_identity import status_radio_ifnames
        text='__WINBOX_SNAP_WIFISTATUS__\n'+json.dumps({'radio0':{'interfaces':[None,1,{'ifname':[]},{'ifname':'ap0'}]},'radio1':[]})
        self.assertEqual(status_radio_ifnames(text),{'radio0':{'ap0'}})


class RadioConfigurationIdentityTests(unittest.TestCase):
    def test_custom_names_and_legacy_band_fields_require_device_declaration(self):
        from modules.capture_services.openwrt.radio_identity import uci_radio_bands
        rows = uci_radio_bands("wireless.wifi_low.band='2g'\n"
            "wireless.wifi_low=wifi-device\nwireless.wifi_high=wifi-device\n"
            "wireless.wifi_high.hwmode='11a'\nwireless.six=wifi-device\n"
            "wireless.six.band='6g'\nwireless.ap=wifi-iface\nwireless.ap.band='5g'\n")
        self.assertEqual(rows, {'wifi_low': '2g', 'wifi_high': '5g', 'six': '6g'})

    def test_explicit_unknown_band_is_not_guessed_from_legacy_mode(self):
        from modules.capture_services.openwrt.radio_identity import uci_radio_bands
        self.assertEqual(uci_radio_bands("wireless.custom=wifi-device\n"
            "wireless.custom.band='other'\nwireless.custom.hwmode='11a'"), {'custom': ''})

    def test_radio_name_validation_rejects_shell_syntax(self):
        from modules.capture_services.openwrt.radio_identity import valid_radio_name
        for name in ('radio0', 'wifi_low', 'custom3'):
            self.assertTrue(valid_radio_name(name))
        for name in ('', None, 'wifi;reboot', '../wifi', 'wifi$(id)', 'wifi name'):
            self.assertFalse(valid_radio_name(name))


class CustomRadioRepairTests(unittest.TestCase):
    def test_declared_custom_radio_is_quoted_and_rechecked(self):
        from modules.capture_services.openwrt.signal_manager import RouterSignalManager
        from modules.capture_services.openwrt.signal_manager import RouterSignal, SignalInventory
        row = RouterSignal(section='ap1', ssid='fixture', mode='ap', radio='wifi_high',
                           band='5g', disabled=False, radio_disabled=False, running='inactive')
        healed = __import__('dataclasses').replace(row, running='active')
        manager = RouterSignalManager(Mock())
        manager._run_command = Mock(return_value=response())
        manager.read = Mock(return_value=SignalInventory(rows=(healed,)))
        result = manager.repair(SignalInventory(rows=(row,)), 'ap1', None)
        self.assertEqual(result.rows, (healed,))
        self.assertEqual(__import__('shlex').split(manager._run_command.call_args.args[1]), ['wifi', 'up', 'wifi_high'])
