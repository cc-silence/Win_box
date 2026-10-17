"""通用 OpenWrt 适配回归，仅用合成数据和模拟执行器。"""
import unittest
from modules.capture_services.openwrt.package_manager import PackageManager, package_error_reason


class PackageAdapterTests(unittest.TestCase):
    def test_detect_by_probe_not_release(self):
        self.assertEqual(PackageManager.from_probe({'opkg':1}).name, 'opkg')
        self.assertEqual(PackageManager.from_probe({'opkg':0,'apk':1}).name, 'apk')
        for flags in ({},{'opkg':1,'apk':1},{'apk':'1'}):
            with self.assertRaises(ValueError): PackageManager.from_probe(flags)

    def test_commands(self):
        for name,add,delete in [('opkg','install','remove'),('apk','add','del')]:
            manager=PackageManager(name)
            self.assertEqual(manager.update(),name+' update')
            self.assertEqual(manager.change(['tmux']),name+' '+add+" tmux")
            self.assertEqual(manager.change(['tmux'],remove=True),name+' '+delete+" tmux")
        self.assertEqual(PackageManager('apk').change(['tmux'],simulate=True),"apk add --simulate tmux")

    def test_no_path_option_or_shell_input(self):
        for name in ('--force','../tmux','x;reboot','tmux\nreboot',''):
            with self.assertRaises(ValueError): PackageManager('apk').change([name])

    def test_plan_allows_new_dependencies(self):
        PackageManager('apk').verify_plan('(1/2) Installing libevent (2.1)\n(2/2) Installing tmux (3.5)\nOK: 1 MiB', ['tmux'])
        PackageManager('apk').verify_plan('OK: 1 MiB in 2 packages', ['tmux'])

    def test_plan_blocks_replacing_any_existing_tool_or_library(self):
        for action in ('Upgrading','Downgrading','Reinstalling','Replacing','Purging','Removing'):
            with self.subTest(action=action),self.assertRaises(ValueError):
                PackageManager('apk').verify_plan('(1/1) '+action+' libc (1 -> 2)',['tmux'])

    def test_uninstall_cannot_autoremove_other_packages(self):
        PackageManager('apk').verify_plan('(1/1) Purging tmux (3.5)', ['tmux'],remove=True)
        with self.assertRaises(ValueError):
            PackageManager('apk').verify_plan('(1/2) Purging tmux (3.5)\n(2/2) Purging libevent (2)', ['tmux'],remove=True)

    def test_unknown_plan_is_not_executed(self):
        for text in ('','random','Upgrading: libc','(1/1) Installing /bad/path (1)'):
            with self.assertRaises(ValueError): PackageManager('apk').verify_plan(text,['tmux'])

    def test_errors_are_not_network_failures(self):
        for text in ('unable to lock database','UNTRUSTED signature','unable to select packages','no such package'):
            self.assertNotIn('DNS', package_error_reason(text))
        self.assertIn('DNS',package_error_reason('network error'))


from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock
import json
from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
from modules.capture_services.openwrt.signal_manager import RouterSignalManager, SignalError


class PackageIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.probe=dict(opkg=0,apk=1,root=1,overlay_kb=64000,lua=0,uci=0,ubus=0,jsonc=0,sha256sum=1,lua_bin='')
        self.calls=[]
        def run(name,command,**kwargs):
            self.calls.append((name,command))
            output=''
            if name.endswith('preflight') or name=='router_signal_probe':output=json.dumps({'result':self.probe})
            if name.endswith('_plan'):output='(1/1) Installing tmux (3.5)\nOK: 1 MiB' if self.probe['apk'] else 'Installing tmux (3.5) to root...'
            return NS(stdout=output,stderr='',exit_code=0,timed_out=False,cancelled=False)
        self.runner=NS(run=Mock(side_effect=run))
        self.manager=OpenWrtDependencyManager(self.runner)

    def test_apk_online_installs_and_previews(self):
        self.manager._install_online(['tmux'],Event(),Mock())
        commands=[c for _,c in self.calls]
        self.assertIn('apk update',commands)
        self.assertIn('apk add --simulate tmux',commands)
        self.assertIn('apk add tmux',commands)
        self.assertFalse(any(c.startswith('opkg ') for c in commands))

    def test_opkg_original_online_path(self):
        self.probe.update(opkg=1,apk=0)
        self.manager._install_online(['tmux'],Event(),Mock())
        self.assertIn('opkg install tmux',[c for _,c in self.calls])
        self.assertIn('opkg --noaction install tmux',[c for _,c in self.calls])

    def test_bad_environment_never_installs(self):
        for changed in ({'root':0},{'overlay_kb':-1},{'overlay_kb':1},{'opkg':1},{'apk':0}):
            with self.subTest(changed=changed):
                original=self.probe.copy();self.probe.update(changed);self.calls.clear()
                with self.assertRaises(SignalError):self.manager._install_online(['tmux'],Event(),Mock())
                self.assertFalse(any(c.startswith(('apk add','opkg install')) for _,c in self.calls))
                self.probe=original

    def test_cancel_never_probes_or_installs(self):
        event=Event();event.set()
        with self.assertRaises(SignalError):self.manager._install_online(['tmux'],event,Mock())
        self.assertEqual(self.calls,[])

    def test_apk_foreign_removal_blocked(self):
        self.manager._execute_stage=Mock(return_value='(1/2) Purging tmux (3)\n(2/2) Purging libevent (2)')
        with self.assertRaises(SignalError):self.manager._package_change(PackageManager('apk'),('tmux',),Event(),remove=True)
        self.manager._execute_stage.assert_called_once()

    def test_signature_error_does_not_trigger_offline_retry(self):
        self.manager._execute_stage=Mock(side_effect=SignalError('transport', '更新软件源失败：签名校验失败'))
        with self.assertRaises(SignalError) as caught:self.manager._install_online(['tmux'],Event(),Mock())
        self.assertEqual(caught.exception.code,'transport')

    def test_signal_dependency_apk_uses_same_adapter_and_retests(self):
        manager=RouterSignalManager(self.runner)
        before=self.probe.copy();after=before|dict(lua=1,uci=1,ubus=1,jsonc=1)
        manager.probe_dependencies=Mock(side_effect=[before,after])
        self.assertEqual(manager.install_dependencies(Event()),after)
        self.assertEqual(manager.probe_dependencies.call_count,2)
        cmds=[c for _,c in self.calls]
        self.assertIn('apk update',cmds)
        self.assertTrue(any(c.startswith('apk add --simulate ') for c in cmds))
        self.assertTrue(any(c.startswith('apk add lua ') for c in cmds))

    def test_probe_preserves_apk_flag(self):
        manager=RouterSignalManager(self.runner)
        self.assertTrue(manager.probe_dependencies(Event())['apk'])


from modules.capture_services.openwrt.device_probe import OpenWrtDeviceProbe,probe_monitor_capability
from modules.capture_services.openwrt.radio_session import OpenWrtRadioSession


class DevicePortabilityTests(unittest.TestCase):
    def test_custom_names_do_not_disappear_or_guess_phy_number(self):
        names=('wifi_main','wifi_guest','radio12')
        status={name:{'interfaces':[{'ifname':'ap'+str(i)}]} for i,name in enumerate(names)}
        config=''.join('wireless.'+name+"='wifi-device'\nwireless."+name+".band='5g'\n" for name in names)
        iw=''.join(f'phy#{9-i}\n Interface ap{i}\n channel 36 (5180 MHz)\n' for i in range(3))
        text=config+'__WINBOX_SNAP_WIFISTATUS__\n'+json.dumps(status)+'\n__WINBOX_IWDEV__\n'+iw
        result=OpenWrtDeviceProbe._parse('',text,'')
        self.assertEqual({r.name for r in result.radios},set(names))
        self.assertTrue(all(r.channel==36 and r.free is False for r in result.radios))

    def test_unknown_monitor_capability_is_not_support(self):
        runner=Mock()
        runner.run.side_effect=RuntimeError('fixture failed')
        self.assertIsNone(probe_monitor_capability(runner,'phy0')[0])
        runner.run.side_effect=None
        for result in (NS(cancelled=False,timed_out=True,exit_code=0,stdout=''),
                       NS(cancelled=False,timed_out=False,exit_code=1,stdout=''),
                       NS(cancelled=False,timed_out=False,exit_code=0,stdout='no mode section')):
            runner.run.return_value=result
            self.assertIsNone(probe_monitor_capability(runner,'phy0')[0])

    def test_known_support_and_explicit_unsupported(self):
        runner=Mock()
        for mode,expected in [('monitor',True),('AP',False)]:
            runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=0,stdout='Supported interface modes:\n * '+mode+'\nBand 1:')
            self.assertIs(probe_monitor_capability(runner,'phy0')[0],expected)

    def test_unknown_capability_cannot_create_interface(self):
        runner=Mock();runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=0,stdout='unknown format')
        with self.assertRaises(RuntimeError):OpenWrtRadioSession(runner).create('fixture','phy0','5G')
        self.assertEqual(runner.run.call_count,1)
        self.assertEqual(runner.run.call_args.args[0],'probe_monitor_capability')


from modules.capture_services.openwrt.signal_package_feed import parse_installed,parse_packages_index,resolve_closure,FeedPackage
from modules.capture_services.openwrt.package_manager import compare_opkg_versions


class DependencyResolutionTests(unittest.TestCase):
    def package(self,name,depends=(),version='2'):
        return FeedPackage(name,version,name+'_2.ipk','a'*64,1,'https://fixture/'+name,depends)

    def test_preserves_installed_versions_and_index_constraints(self):
        installed=parse_installed('libc - 1.2.3-r4\nother - 2\n')
        self.assertEqual(installed,{'libc','other'})
        self.assertEqual(installed.versions['libc'],'1.2.3-r4')
        text='Package: root\nVersion: 2\nFilename: root_2.ipk\nSHA256sum: '+'a'*64+'\nSize: 1\nDepends: libc (>= 1.2.3), choiceA | choiceB\n'
        self.assertEqual(parse_packages_index(text,'https://fixture/Packages')['root'].depends,('libc (>= 1.2.3)','choiceA | choiceB'))

    def test_installed_old_library_is_not_implicitly_satisfied_or_replaced(self):
        index={'root':self.package('root',('libc (>= 2)',)),'libc':self.package('libc')}
        check=lambda left,op,right:int(left)>=int(right)
        with self.assertRaises(ValueError):resolve_closure(index,['root'],parse_installed('libc - 1'),check)
        result=resolve_closure(index,['root'],parse_installed('libc - 2'),check)
        self.assertEqual([p.name for p in result],['root'])
        with self.assertRaises(ValueError):resolve_closure(index,['root'],{'libc'},check)

    def test_missing_dependency_version_is_checked_and_comparisons_cached(self):
        index={'root':self.package('root',('libc (>= 2)','libc (>= 2)')),'libc':self.package('libc')}
        compare=Mock(return_value=True)
        self.assertEqual([p.name for p in resolve_closure(index,['root'],set(),compare)],['libc','root'])
        compare.assert_called_once_with('2','>=','2')
        compare.return_value=False
        with self.assertRaises(ValueError):resolve_closure(index,['root'],set(),compare)

    def test_alternative_prefers_installed_package(self):
        index={'root':self.package('root',('missing | existing',))}
        self.assertEqual([p.name for p in resolve_closure(index,['root'],{'existing'})],['root'])

    def test_failed_alternative_does_not_leak_its_partial_closure(self):
        index={p.name:p for p in (self.package('root',('broken | good',)),self.package('broken',('unused','missing')),self.package('unused'),self.package('good'))}
        self.assertEqual([p.name for p in resolve_closure(index,['root'])],['good','root'])

    def test_unversioned_installed_virtual_provider(self):
        provider=self.package('provider')
        index={'root':self.package('root',('virtual',)),'virtual':provider}
        self.assertEqual([p.name for p in resolve_closure(index,['root'],{'provider'})],['root'])

    def test_kernel_modules_not_guessed_from_generic_arch_feed(self):
        index={'root':self.package('root',('kmod-test',)),'kmod-test':self.package('kmod-test')}
        with self.assertRaises(ValueError):resolve_closure(index,['root'])
        self.assertEqual([p.name for p in resolve_closure(index,['root'],{'kmod-test'})],['root'])

    def test_invalid_syntax_cycles_and_oversized_closure(self):
        for depends in (('bad;command',),('root',)):
            with self.assertRaises(ValueError):resolve_closure({'root':self.package('root',depends)},['root'])
        index={f'p{i}':self.package(f'p{i}',(f'p{i+1}',) if i<65 else ()) for i in range(66)}
        with self.assertRaises(ValueError):resolve_closure(index,['p0'])

    def test_comparison_uses_remote_opkg_and_propagates_cancel_timeout(self):
        runner=Mock();runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=0)
        self.assertTrue(compare_opkg_versions(runner,'1:2~rc1','>=','1:1',Event()))
        self.assertIn('opkg compare-versions',runner.run.call_args.args[1])
        runner.run.return_value.exit_code=1
        self.assertFalse(compare_opkg_versions(runner,'1','>=','2',Event()))
        runner.run.return_value.cancelled=True
        with self.assertRaises(InterruptedError):compare_opkg_versions(runner,'1','>=','2',Event())

    def test_opkg_preflight_blocks_existing_package_replacement(self):
        manager=PackageManager('opkg')
        manager.verify_plan('Installing tmux (3.5) to root...', ['tmux'])
        manager.verify_plan('Removing package tmux from root...', ['tmux'],remove=True)
        manager.verify_plan('Package tmux (3.5) installed in root is up to date.', ['tmux'])
        for text in ('Upgrading libc on root from 1 to 2...','Downgrading libc on root from 2 to 1...','Removing package dropbear from root...',''):
            with self.assertRaises(ValueError):manager.verify_plan(text,['tmux'])


class MinimalFirmwareTests(unittest.TestCase):
    def test_missing_iw_is_an_installable_dependency(self):
        manager=OpenWrtDependencyManager(Mock())
        manager._probe_command=Mock(side_effect=lambda name,_:('missing','') if name=='iw' else ('ready','1'))
        result=next(x for x in manager.check({'scan':True},True) if x.key=='scan')
        self.assertEqual(result.state.value,'missing')
        self.assertEqual(result.missing_packages,('iw',))

    def test_probe_error_is_unknown_and_has_no_install_list(self):
        manager=OpenWrtDependencyManager(NS(run=Mock(return_value=NS(stdout='',stderr='',exit_code=1,timed_out=False,cancelled=False))))
        result=next(x for x in manager.check({'scan':True},True) if x.key=='scan')
        self.assertEqual(result.state.value,'unknown')
        self.assertFalse(result.missing_packages)

    def test_per_check_cache_does_not_survive_to_next_device(self):
        manager=OpenWrtDependencyManager(Mock());manager._probe_command=Mock(return_value=('ready','1'))
        for _ in range(2):manager.check({'scan':True,'handshake':True},True)
        calls=[c.args[0] for c in manager._probe_command.call_args_list]
        self.assertEqual(calls.count('iw'),2)
        self.assertEqual(calls.count('airodump-ng'),2)

    def test_missing_iw_does_not_fail_device_login_probe(self):
        def run(name,command,**kwargs):
            out=''
            if name=='system_info':out="DISTRIB_RELEASE='25.12.0'\nDISTRIB_TARGET='mediatek/filogic'\nDISTRIB_ARCH='aarch64_cortex-a53'\n__WINBOX_PACKAGE_MANAGER__=apk\n"
            if name=='wireless_tools':out='MISSING'
            if name=='wireless_info':out="wireless.wifi_main=wifi-device\nwireless.wifi_main.band='2g'\n"
            if name=='storage_info':out='/dev/root 1000 100 900 10% /\n'
            return NS(stdout=out,stderr='',exit_code=0,cancelled=False,timed_out=False)
        runner=NS(run=Mock(side_effect=run))
        device=OpenWrtDeviceProbe(runner).probe(Event())
        self.assertEqual(device.version,'25.12.0')
        self.assertEqual(device.radios[0].name,'wifi_main')
        self.assertIsNone(device.radios[0].free)
        self.assertNotIn('wireless_iwdev',[c.args[0] for c in runner.run.call_args_list])

    def test_profiles_do_not_depend_on_router_model_or_radio_count(self):
        profiles=(('XDR6088','mediatek/filogic','aarch64_cortex-a53','aarch64'),
                  ('N60 Pro','mediatek/filogic','aarch64_cortex-a53','aarch64'),
                  ('Redmi AX6000','mediatek/filogic','aarch64_cortex-a53','aarch64'),
                  ('R6220','ramips/mt7621','mipsel_24kc','mips'))
        for model,target,arch,cpu in profiles:
            for release,manager in (('23.05.5','opkg'),('24.10.6','opkg'),('25.12.0','apk')):
                with self.subTest(model=model,release=release):
                    system=f"DISTRIB_RELEASE='{release}'\nDISTRIB_TARGET='{target}'\nDISTRIB_ARCH='{arch}'\n__WINBOX_MODEL__={model}\n__WINBOX_UNAME__={cpu}\n__WINBOX_PACKAGE_MANAGER__={manager}\n"
                    device=OpenWrtDeviceProbe._parse(system,'','')
                    self.assertEqual((device.model,device.version,device.target,device.package_architecture,device.package_manager),(model,release,target,arch,manager))


from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import ANY, patch
from modules.capture_services.openwrt import dependency_manager as dm


class OfflineInstallProtectionTests(unittest.TestCase):
    def test_local_paths_are_restricted_and_apk_never_consumes_ipk(self):
        manager=PackageManager('opkg')
        self.assertIn('--noaction',manager.local_install(['/tmp/winbox-dependency-pkgs/tmux_3.ipk'],simulate=True))
        # 24.10 的 libuci-lua/libubus-lua/luci-lib-jsonc 版本号含 ~，离线安装必须接受。
        tilde='libuci-lua_2025.01.20~16ff0bad-r1_aarch64_cortex-a53.ipk'
        self.assertIn(tilde,manager.local_install(['/tmp/winbox-signal-pkgs/'+tilde]))
        for path in ('/etc/other.ipk','/tmp/winbox-dependency-pkgs/../other.ipk','/tmp/winbox-dependency-pkgs/a;reboot.ipk'):
            with self.assertRaises(ValueError):manager.local_install([path])
        with self.assertRaises(ValueError):PackageManager('apk').local_install(['/tmp/winbox-dependency-pkgs/tmux_3.ipk'])

    def offline_attempt(self,plan):
        manager=OpenWrtDependencyManager(Mock())
        manager._preflight=Mock(return_value=PackageManager('opkg'))
        manager._execute=Mock(return_value='')
        manager._execute_stage=Mock(side_effect=lambda name,*args:plan if name.endswith('_plan') else '')
        manager._sftp_usable=Mock(return_value=False)
        with TemporaryDirectory() as folder:
            package=Path(folder)/'tmux_3.ipk';package.write_bytes(b'fixture')
            with patch.object(dm,'download_profile_packages',return_value=[package]):
                try:
                    manager._install_offline(['tmux'],NS(version='24.10.6',package_architecture='mipsel_24kc',package_manager='opkg'),folder,False,Event(),Mock(),uploader=Mock())
                except SignalError:
                    pass
        return manager

    def test_offline_install_is_previewed_and_cleanup_runs(self):
        manager=self.offline_attempt('Installing tmux (3) to root...')
        actions=[call.args[0] for call in manager._execute_stage.call_args_list]
        self.assertLess(actions.index('dependency_local_plan'),actions.index('dependency_offline_install'))
        self.assertEqual(manager._execute.call_args.args[0],'dependency_cleanup')

    def test_offline_replacement_blocked_and_cleanup_still_runs(self):
        manager=self.offline_attempt('Upgrading libc on root from 1 to 2...')
        self.assertNotIn('dependency_offline_install',[call.args[0] for call in manager._execute_stage.call_args_list])
        self.assertEqual(manager._execute.call_args.args[0],'dependency_cleanup')

    def test_apk_offline_delegates_to_apk_installer(self):
        """apk（25.12+）离线现在交给 ApkOfflineInstaller；不再按 opkg 传包/本地安装。"""
        manager=OpenWrtDependencyManager(Mock());uploader=Mock()
        manager._execute_stage=Mock()
        device=NS(version='25.12.0',package_architecture='aarch64_cortex-a53',package_manager='apk')
        with patch("modules.capture_services.openwrt.apk_offline.ApkOfflineInstaller") as installer:
            manager._install_offline(['tmux'],device,None,False,Event(),Mock(),uploader)
        installer.assert_called_once()
        self.assertIs(installer.call_args.kwargs['uploader'],uploader)
        installer.return_value.install.assert_called_once_with(('tmux',),device,ANY,ANY)
        manager._execute_stage.assert_not_called()
        uploader.assert_not_called()
