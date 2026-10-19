"""只读详情、显示开关和行复用回归。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch
from PySide6.QtWidgets import QApplication
from modules.capture_services.openwrt.signal_details import parse_details, SignalDetails, SignalClient
from modules.capture_services.openwrt.signal_models import RouterSignal, SignalInventory, SignalSnapshot
from modules.capture_services.openwrt.signal_manager import RouterSignalManager, SignalError
from modules.capture_services.openwrt.signal_commands import signal_command
from modules.capture_services.openwrt.command_runner import _command_request
from modules.capture_services.test_signal_install_button import _StubService
from modules.capture_services.test_login_regressions import _SignalOwner
from modules.capture_services.router_signal_service import RouterSignalService
from modules.main_pages.packet_capture.openwrt.router_signal_page import RouterSignalPage

class DetailsTests(unittest.TestCase):
    def test_optional_and_unknown_are_distinct_from_empty_ready(self):
        self.assertIsNone(parse_details(None))
        self.assertEqual(parse_details({'clients_state':'unavailable'}).clients_state,'unavailable')
        self.assertEqual(parse_details({'clients_state':'ready','clients':{}}).clients,())
    def test_client_validation_and_unknown_signal(self):
        d=parse_details({'clients_state':'ready','clients':[{'mac':'AA:BB:CC:DD:EE:FF','ip':'192.168.1.2','name':'test','signal':-51}]})
        self.assertEqual(d.clients[0].mac,'aa:bb:cc:dd:ee:ff');self.assertEqual(d.clients[0].signal,-51)
        for bad in ({'clients_state':'bogus'},{'clients_state':'ready','clients':[{'mac':'bad'}]},
                    {'channel':'bad\nvalue'}, {'configured':1}, {'clients':[{'mac':'aa:bb:cc:dd:ee:ff','ip':'bad'}]}):
            with self.assertRaises(ValueError):parse_details(bad)
    def test_unsigned_driver_signal_becomes_signed_dbm(self):
        d=parse_details({'clients_state':'ready','clients':[{'mac':'aa:bb:cc:dd:ee:ff','signal':4294967246}]})
        self.assertEqual(d.clients[0].signal,-50)
    def test_details_are_only_in_opted_in_command_and_use_stdin(self):
        normal=signal_command('read');extended=signal_command('read',details=True)
        self.assertNotIn('get_clients',normal);self.assertIn('get_clients',extended)
        self.assertLess(len(normal.encode()),8192)
        request,payload=_command_request(extended)
        self.assertLess(len(request.encode()),8192);self.assertIn(b'get_clients',payload)
        self.assertNotIn('uci set',extended)
    def test_manager_preserves_optional_fields(self):
        data={'revision':'a'*64,'rows':[dict(section='home',ssid='Home',mode='ap',radio='radio3',band='5g',disabled=False,radio_disabled=False,running='active',reason='',details={'interface':'phy7-ap0','clients_state':'ready'},runtime_note='pending')]}
        m=RouterSignalManager(Mock());m._run=Mock(return_value=data)
        result=m.read(None,details=True)
        self.assertEqual(result.rows[0].details.interface,'phy7-ap0')
        self.assertTrue(result.rows[0].runtime_note)
        m._run.assert_called_once_with('read',None,details=True)
        data['rows'][0]['details']['clients_state']='bad'
        with self.assertRaises(SignalError):m.read(None)
    def test_checkbox_requests_one_background_refresh_and_never_when_off(self):
        owner=_SignalOwner();s=RouterSignalService(owner);s.snapshot=SignalSnapshot(connected=True);s.refresh=Mock()
        s.set_details_enabled(False);s.refresh.assert_not_called()
        s.set_details_enabled(True);s.set_details_enabled(True);s.refresh.assert_called_once()
        s.set_details_enabled(False);self.assertFalse(s.details_enabled)

class DetailsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.service=_StubService();self.service.set_details_enabled=Mock()
        self.page=RouterSignalPage(self.service,None)
        self.row=RouterSignal('home','Home','ap','radio7','5g',False,False,'active',details=SignalDetails('phy7-ap0','36','HE80','sae',(SignalClient('aa:bb:cc:dd:ee:ff','192.168.1.2','Phone',-50),),'ready'))
        self.apply(self.row)
    def tearDown(self):self.page.close();self.page.deleteLater();self.app.processEvents()
    def apply(self,row):
        self.service.snapshot=SignalSnapshot(inventory=SignalInventory((row,),'a'*64),connected=True,stale=False)
        self.page.apply_snapshot(self.service.snapshot)
    def test_default_hidden_then_show_and_hide(self):
        w=self.page._row_widgets['home'];self.assertFalse(self.page.details_check.isChecked());self.assertTrue(w.detail_label.isHidden())
        self.page.details_check.setChecked(True);self.assertFalse(w.detail_label.isHidden());self.assertIn('Phone',w.detail_label.text())
        self.service.set_details_enabled.assert_called_with(True)
        self.page.details_check.setChecked(False);self.assertTrue(w.detail_label.isHidden())
    def test_refresh_reuses_widget_and_click_uses_latest_row(self):
        w=self.page._row_widgets['home'];button=w.button
        updated=replace(self.row,disabled=True,ssid='Changed')
        self.apply(updated);self.assertIs(self.page._row_widgets['home'],w);self.assertIs(w.button,button)
        with patch.object(self.page,'_request_change') as change:
            button.click();change.assert_called_once_with(updated)
    def test_busy_update_does_not_rebuild_or_allow_changes(self):
        w=self.page._row_widgets['home'];self.page.apply_snapshot(replace(self.service.snapshot,busy=True))
        self.assertIs(self.page._row_widgets['home'],w);self.assertFalse(w.button.isEnabled())
    def test_deleted_rows_are_removed_and_no_stale_labels_retained(self):
        removed=self.page._row_widgets["home"]
        self.service.snapshot=SignalSnapshot(connected=True)
        self.page.apply_snapshot(self.service.snapshot)
        self.assertTrue(removed.isHidden())
        self.assertFalse(self.page._row_widgets);self.assertFalse(self.page._name_labels)

if __name__=='__main__':unittest.main()
