"""常用管理工具离线回归，不连接真实设备或安装软件。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from dataclasses import replace
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from pathlib import Path

from PySide6.QtWidgets import QApplication, QWidget, QPushButton, QVBoxLayout
from modules.capture_services.openwrt.common_tool_dependencies import TOOLS, TOOL_KEYS, check_tools
from modules.capture_services.openwrt.command_runner import RemoteCommandResult
from modules.capture_services.openwrt.models import DependencyInfo, DependencyState, OpenWrtConnectionState
from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
from modules.capture_services.test_dependency_groups import Owner
from modules.main_pages.packet_capture.openwrt.common_tool_section import CommonToolSection


def response(text='', code=0, **kwargs):
    return RemoteCommandResult('fixture', code, text, **kwargs)


def rows(state='ready'):
    return tuple(DependencyInfo(t.key,t.title,DependencyState(state),
        t.package_names if state=='missing' else ()) for t in TOOLS)


class CommonProbeTests(unittest.TestCase):
    def runner(self, marker, listing):
        return NS(run=Mock(side_effect=lambda name,*a,**k:
            response(marker+'\n'+listing+'\n__PACKAGES_END__\n') if name.endswith('packages') else response('READY')))

    def test_both_package_managers_and_commands(self):
        for marker,listing in (('__OPKG__','base-files - 1\nluci-app-commands - 1'),
                               ('__APK__','base-files\nluci-app-commands')):
            with self.subTest(marker=marker):
                runner=self.runner(marker,listing)
                result=check_tools(runner,TOOL_KEYS)
                self.assertEqual([r.state.value for r in result],['ready','ready','ready','missing','missing','unknown'])
                self.assertEqual(runner.run.call_count,4)
                self.assertEqual(next(r for r in result if r.key=='luci_commands_zh').missing_packages,('luci-i18n-commands-zh-cn',))

    def test_single_command_does_not_query_package_database(self):
        runner=NS(run=Mock(return_value=response('MISSING')))
        result=check_tools(runner,{'iw'})
        self.assertEqual(result[0].state,DependencyState.MISSING)
        self.assertEqual(runner.run.call_count,1)
        self.assertNotIn('apk',runner.run.call_args.args[1])

    def test_database_failure_truncation_and_malformed_data_stay_unknown(self):
        for result in (response('',1),response('__OPKG__\nbase-files - 1\n'),
                       response('__APK__\nbase files\n__PACKAGES_END__'),
                       response('__APK__\n__PACKAGES_END__'),response('',timed_out=True)):
            runner=NS(run=Mock(return_value=result))
            self.assertTrue(all(r.state==DependencyState.UNKNOWN for r in check_tools(runner,{'luci_commands','luci_base_zh'})))

    def test_cancel_propagates_even_if_event_is_not_set(self):
        runner=NS(run=Mock(return_value=response('',cancelled=True)))
        for key in ('iw','luci_commands'):
            with self.assertRaises(InterruptedError):check_tools(runner,{key},Event())

    def test_disconnect_propagates(self):
        runner=NS(run=Mock(side_effect=OSError()),ssh_client=NS(connected=False))
        with self.assertRaises(RuntimeError):check_tools(runner,{'iw'})

    def test_manager_install_only_selected_missing_root(self):
        manager=OpenWrtDependencyManager(Mock())
        manager._install_online=Mock()
        missing=rows('missing')[3]
        ready=replace(missing,state=DependencyState.READY,missing_packages=())
        manager.check=Mock(side_effect=[(missing,),(ready,)])
        manager.install_all({missing.key:True},None,None,None,Event(),include_sftp=False)
        self.assertEqual(manager._install_online.call_args.args[0],[missing.missing_packages[0]])

    def test_package_mapping_matches_command_list(self):
        for tool in TOOLS:
            self.assertEqual(OpenWrtDependencyManager.FEATURE_PACKAGES[tool.key],tool.package_names)


class CommonTaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.owner=Owner();self.service=self.owner.dependency_service
        self.service.manager.install_all=Mock(return_value=rows())
        self.service.manager.uninstall_packages=Mock(return_value=rows('missing'))
        self.probe=patch('modules.capture_services.dependency_service.check_tools',return_value=rows())
        self.probe_mock=self.probe.start();self.addCleanup(self.probe.stop)
    def tearDown(self):self.owner.deleteLater();self.app.processEvents()

    def test_selected_scope_busy_and_unrelated_features_preserved(self):
        self.assertTrue(self.service.install_async({'scan':True},scope='luci_commands'))
        self.assertEqual(self.service.task.items,('luci_commands',))
        self.assertFalse(self.service.install_async({},scope='iw'))
        self.owner.run()
        call=self.service.manager.install_all.call_args
        self.assertEqual(call.args[0],{'luci_commands':True})
        self.assertFalse(call.kwargs['include_sftp'])
        actual={r.key:r.state.value for r in self.owner.openwrt_snapshot.dependencies}
        self.assertEqual(actual['scan'],'ready');self.assertEqual(actual['sftp'],'missing')
        self.assertEqual(actual['luci_commands'],'ready')

    def test_install_success_requires_actual_recheck(self):
        self.probe_mock.return_value=rows('missing')
        done=Mock();self.service.taskFinished.connect(done)
        self.service.install_async({},scope='luci_commands');self.owner.run()
        self.assertFalse(done.call_args.args[1])

    def test_uninstall_is_exact_and_rechecked(self):
        self.probe_mock.return_value=rows('missing')
        self.service.uninstall_async({},scope='luci_base_zh');self.owner.run()
        self.assertEqual(self.service.manager.uninstall_packages.call_args.args[4],('luci-i18n-base-zh-cn',))
        self.assertFalse(self.service.manager.uninstall_packages.call_args.kwargs['include_sftp'])

    def test_scope_rejects_other_packages_and_capture_uninstall(self):
        with self.assertRaises(ValueError):self.service.uninstall_async({},['tmux'],scope='iw')
        with self.assertRaises(ValueError):self.service.uninstall_async({},['iw'],scope='capture')
        with self.assertRaises(ValueError):self.service.check_tool_async('invalid')

    def test_capture_batch_list_excludes_common_tools(self):
        self.assertEqual(self.service.installed_packages(rows(),include_sftp=False),[])

    def test_cancel_rechecks_and_preserves_first_error(self):
        self.service.manager.install_all.side_effect=InterruptedError('fixture cancelled')
        done=Mock();self.service.taskFinished.connect(done)
        self.service.install_async({},scope='iw');self.owner.run()
        self.assertTrue(self.probe_mock.called)
        self.assertFalse(done.call_args.args[1])
        self.assertIn('fixture cancelled',done.call_args.args[2])

    def test_new_device_does_not_receive_old_result(self):
        self.service.install_async({},scope='iw')
        self.owner.openwrt_backend.ssh_client._client=object()
        self.owner.run()
        self.assertFalse(any(r.key=='iw' and r.state==DependencyState.READY for r in self.owner.openwrt_snapshot.dependencies))


class CommonPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.owner=Owner();self.parent=QWidget()
        self.section=CommonToolSection(self.parent,self.owner)
    def tearDown(self):
        self.section.dispose();self.parent.deleteLater();self.owner.deleteLater();self.app.processEvents()

    def test_all_labels_contain_chinese_and_real_package_name(self):
        self.assertEqual(len(self.section.rows),8)
        for tool in TOOLS:
            self.assertIn(tool.title,self.section.names[tool.key].text())
            self.assertIn(tool.package,self.section.names[tool.key].text())
        self.assertIn('openssh-sftp-server',self.section.names['sftp'].text())
        self.assertIn('tmux',self.section.names['terminal'].text())

    def test_unlogged_state_and_installed_state_buttons(self):
        snapshot=replace(self.owner.openwrt_snapshot,connection_state=OpenWrtConnectionState.DISCONNECTED)
        self.section.apply_snapshot(snapshot)
        self.assertTrue(all(not button.isEnabled() for _,button in self.section.rows.values()))
        snapshot=replace(self.owner.openwrt_snapshot,dependencies=rows())
        self.section.apply_snapshot(snapshot)
        for tool in TOOLS:self.assertEqual(self.section.rows[tool.key][1].text(),'卸载' if tool.removable else '检查依赖')

    def test_confirm_cancel_does_not_start_install(self):
        self.owner.openwrt_backend.snapshot=replace(self.owner.openwrt_snapshot,dependencies=rows('missing'))
        self.owner.dependency_service.install_async=Mock()
        with patch('modules.main_pages.packet_capture.openwrt.common_tool_section.ConfirmDialog') as dialog:
            dialog.return_value.exec.return_value=0;dialog.Accepted=1
            self.section._clicked('luci_commands')
            self.assertIn('luci-app-commands',dialog.call_args.args[1])
        self.owner.dependency_service.install_async.assert_not_called()

    def test_confirm_install_routes_to_exact_scope(self):
        self.owner.openwrt_backend.snapshot=replace(self.owner.openwrt_snapshot,dependencies=rows('missing'))
        self.owner.dependency_service.install_async=Mock()
        with patch('modules.main_pages.packet_capture.openwrt.common_tool_section.ConfirmDialog') as dialog:
            dialog.return_value.exec.return_value=1;dialog.Accepted=1
            self.section._clicked('iwinfo')
        self.owner.dependency_service.install_async.assert_called_once_with({'iwinfo':True},scope='iwinfo')

    def test_row_click_selects_without_installing(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.section._clicked=Mock()
        layout=QVBoxLayout(self.parent);layout.addWidget(self.section.card)
        self.parent.resize(900,500);self.parent.show();self.app.processEvents()
        row=self.section.row_widgets['terminal']
        QTest.mouseClick(row,Qt.LeftButton,pos=row.rect().center())
        self.assertEqual(self.section.selected_key,'terminal')
        self.assertEqual(sum(bool(row.property('selected')) for row in self.section.row_widgets.values()),1)
        self.section._clicked.assert_not_called()
        self.section.rows['iw'][1].setEnabled(True)
        QTest.mouseClick(self.section.rows['iw'][1],Qt.LeftButton)
        self.assertEqual(self.section.selected_key,'iw')
        self.section._clicked.assert_called_once_with('iw')

    def test_keyboard_moves_row_selection(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        layout=QVBoxLayout(self.parent);layout.addWidget(self.section.card)
        self.parent.show();self.app.processEvents()
        row=self.section.row_widgets['sftp'];row.setFocus();self.app.processEvents()
        QTest.keyClick(row,Qt.Key_Down)
        self.assertEqual(self.section.selected_key,'terminal')

    def test_alternate_and_selected_background_pixels_in_both_themes(self):
        from modules.main_pages.base_page_styles import inject_font_points,font_family
        layout=QVBoxLayout(self.parent);layout.addWidget(self.section.card)
        for theme in ('light','dark'):
            path=Path(__file__).resolve().parents[2]/'themes/page_partials'/('packet_capture_'+theme+'.qss')
            qss=inject_font_points(path.read_text(encoding='utf-8'),12,10,9,None).replace('__FONT_FAMILY__',font_family(None))
            self.parent.setStyleSheet(qss);self.section.set_light_theme(theme=='light')
            self.parent.resize(900,500);self.parent.show();self.app.processEvents()
            self.section._select_row('terminal');self.app.processEvents()
            def color(key):
                row=self.section.row_widgets[key]
                return row.grab().toImage().pixelColor(row.width()//2,2).name()
            self.assertNotEqual(color('iw'),color('iwinfo'))
            self.assertNotIn(color('terminal'),[color('iw'),color('iwinfo')])
            previous=color('terminal')
            self.section._select_row('iw');self.app.processEvents()
            self.assertEqual(color('iw'),previous)
            self.assertEqual(color('terminal'),color('iwinfo'))

    def test_two_themes_four_scales_compact_buttons_fit(self):
        from modules.main_pages.base_page_styles import inject_font_points,font_family
        layout=QVBoxLayout(self.parent);layout.addWidget(self.section.card)
        for theme in ('light','dark'):
            for scale in (1,1.25,1.5,1.75):
                path=Path(__file__).resolve().parents[2]/'themes/page_partials'/('packet_capture_'+theme+'.qss')
                qss=inject_font_points(path.read_text(encoding='utf-8'),12*scale,10*scale,9*scale,None).replace('__FONT_FAMILY__',font_family(None))
                self.parent.setStyleSheet(qss);self.section.set_light_theme(theme=='light')
                self.parent.resize(int(530*scale),int(600*scale));self.parent.show();self.app.processEvents()
                reference=QPushButton('reference',self.parent)
                reference.setObjectName('captureSecondaryButton');reference.ensurePolished()
                for status,button in self.section.rows.values():
                    self.assertTrue(button.property('compactDependency'))
                    self.assertGreaterEqual(button.height(),button.fontMetrics().height()+4)
                    self.assertLess(button.sizeHint().height(),reference.sizeHint().height())
                reference.deleteLater()
                self.assertFalse(self.parent.grab().isNull())


class SignalCommonDependencyTests(unittest.TestCase):
    def test_probe_checks_real_modules_and_reports_exact_missing(self):
        from .openwrt.common_tool_dependencies import check_signal_support
        manager='modules.capture_services.openwrt.signal_manager.RouterSignalManager'
        for state,missing in (({'lua':True,'uci':True,'ubus':True,'jsonc':True,'sha256sum':True},()),
                              ({'lua':True,'uci':False,'ubus':True,'jsonc':False,'sha256sum':True},('libuci-lua','luci-lib-jsonc'))):
            with patch(manager) as factory:
                factory.return_value.probe_dependencies.return_value=state
                item=check_signal_support(NS(run=Mock()))
                self.assertEqual(item.missing_packages,missing)
                self.assertEqual(item.state,DependencyState.MISSING if missing else DependencyState.READY)

    def test_probe_timeout_is_unknown_and_cancellation_propagates(self):
        from .openwrt.common_tool_dependencies import check_signal_support
        from .openwrt.signal_manager import SignalError
        with patch('modules.capture_services.openwrt.signal_manager.RouterSignalManager') as factory:
            factory.return_value.probe_dependencies.side_effect=SignalError('transport','fixture')
            self.assertEqual(check_signal_support(NS()).state,DependencyState.UNKNOWN)
            factory.return_value.probe_dependencies.side_effect=SignalError('cancelled','fixture')
            with self.assertRaises(InterruptedError):check_signal_support(NS())

    def test_signal_uses_existing_installer_instead_of_capture_space_limit(self):
        manager=OpenWrtDependencyManager(Mock())
        missing=next(item for item in rows('missing') if item.key=='signal')
        ready=replace(missing,state=DependencyState.READY,missing_packages=())
        manager.check=Mock(side_effect=[(missing,),(ready,),(ready,)])
        manager._install_online=Mock()
        with patch('modules.capture_services.openwrt.signal_manager.RouterSignalManager') as factory:
            manager.install_all({'signal':True},None,NS(),None,Event(),include_sftp=False)
            factory.return_value.install_auto.assert_called_once()
        manager._install_online.assert_not_called()

    def test_shared_lua_libraries_cannot_be_uninstalled(self):
        from .openwrt.dependency_manager import _removable_packages
        from .openwrt.signal_commands import SIGNAL_PACKAGES
        self.assertFalse(set(SIGNAL_PACKAGES).intersection(_removable_packages()))
        app=QApplication.instance() or QApplication([])
        owner=Owner()
        try:
            with self.assertRaises(ValueError):owner.dependency_service.uninstall_async({},scope='signal')
        finally:owner.deleteLater();app.processEvents()
