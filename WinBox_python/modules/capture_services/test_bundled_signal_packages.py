"""Offline regressions for signal-only shared resources and install ordering."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from .openwrt.bundled_signal_packages import SignalBundleRepository, SignalBundleUnavailable
from .openwrt.signal_commands import SIGNAL_PACKAGES
from .openwrt.signal_package_feed import parse_installed
from .openwrt.signal_manager import RouterSignalManager, SignalError


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.device=NS(distribution='OpenWrt',package_manager='opkg',version='23.05.5',package_architecture='mipsel_24kc')
        self.rows=[]
        for name in SIGNAL_PACKAGES:
            raw=name.encode();sha=hashlib.sha256(raw).hexdigest();filename=name+'_1_mipsel_24kc.ipk'
            blob='objects/'+sha+'/'+filename
            path=self.root/blob;path.parent.mkdir(parents=True);path.write_bytes(raw)
            self.rows.append(dict(name=name,version='1',architecture='mipsel_24kc',filename=filename,
                sha256=sha,size=len(raw),blob=blob,depends=['libc'],
                url='https://downloads.openwrt.org/releases/23.05.5/packages/mipsel_24kc/base/'+filename))
        self.profile=dict(version='23.05.5',architecture='mipsel_24kc',package_manager='opkg',roots=list(SIGNAL_PACKAGES),packages=self.rows)
        self.catalog=dict(schema_version=1,purpose='signal-management',profiles=[self.profile])
        self.save();self.repo=SignalBundleRepository(self.root)
        self.installed=parse_installed('libc - 1')
    def save(self):
        (self.root/'catalog.json').write_text(json.dumps(self.catalog),encoding='utf-8')
    def test_selects_only_missing_and_preserves_resources(self):
        selected=self.repo.select(self.device,parse_installed('libc - 1\nlua - 1'))
        self.assertEqual(len(selected),3)
        self.assertEqual(self.repo.verify_all()['files'],4)
        self.assertTrue(all(p.exists() for p in selected))
    def test_no_matching_firmware_architecture_or_package_manager(self):
        for key,value in (('version','24.10.5'),('package_architecture','mips_24kc'),
                          ('distribution','ImmortalWrt'),('package_manager','apk')):
            device=NS(**vars(self.device));setattr(device,key,value)
            self.assertFalse(self.repo.matches(device))
            with self.assertRaises(SignalBundleUnavailable):self.repo.select(device,self.installed)
    def test_corrupt_missing_and_escaping_objects_are_rejected(self):
        path=self.root/self.rows[0]['blob'];original=path.read_bytes()
        path.write_bytes(b'x'*len(original))
        with self.assertRaises(SignalBundleUnavailable):self.repo.select(self.device,self.installed)
        path.unlink()
        with self.assertRaises(SignalBundleUnavailable):self.repo.select(self.device,self.installed)
        self.rows[0]['blob']='../outside.ipk';self.save()
        with self.assertRaises(SignalBundleUnavailable):self.repo.select(self.device,self.installed)
    def test_core_libraries_must_exist_and_version_mismatch_never_replaces_them(self):
        with self.assertRaises(SignalBundleUnavailable):self.repo.select(self.device,parse_installed(''))
        self.rows[0]['depends']=['libc (>= 2)'];self.save()
        with self.assertRaises(SignalBundleUnavailable):self.repo.select(self.device,self.installed,lambda *a:False)
    def test_cancel_propagates(self):
        event=Event();event.set()
        with self.assertRaises(InterruptedError):self.repo.select(self.device,self.installed,cancel_event=event)
    def test_all_resources_verified_and_deduplicated(self):
        second=dict(self.profile,version='23.05.6',packages=[dict(row,url=row['url'].replace('23.05.5','23.05.6')) for row in self.rows])
        self.catalog['profiles'].append(second);self.save()
        summary=self.repo.verify_all()
        self.assertEqual(summary,dict(profiles=2,files=4,bytes=sum(r['size'] for r in self.rows)))

    def manager(self,plan='Installing lua (1) to root...'):
        manager=RouterSignalManager(Mock())
        before=dict(lua=False,uci=False,ubus=False,jsonc=False,sha256sum=True,opkg=True,apk=False,root=True,overlay_kb=2048)
        after=dict(before,lua=True,uci=True,ubus=True,jsonc=True)
        manager.probe_dependencies=Mock(side_effect=[before,after])
        def stage(name,*args):
            if name=='router_signal_list_installed':return 'libc - 1'
            if name=='router_signal_local_plan':return plan
            return ''
        manager._execute_stage=Mock(side_effect=stage);manager._execute=Mock(return_value='')
        manager.install_dependencies=Mock(return_value=after)
        return manager,after
    def test_bundled_route_never_updates_or_downloads_sources(self):
        manager,after=self.manager();upload=Mock()
        with patch('modules.capture_services.openwrt.bundled_signal_packages.SignalBundleRepository',return_value=self.repo), \
                patch('modules.capture_services.openwrt.signal_manager.download_profile_packages',side_effect=AssertionError('network called')):
            self.assertEqual(manager.install_auto(self.device,None,Event(),uploader=upload),after)
        manager.install_dependencies.assert_not_called()
        self.assertEqual(upload.call_count,4)
        actions=[c.args[0] for c in manager._execute_stage.call_args_list]
        self.assertLess(actions.index('router_signal_local_plan'),actions.index('router_signal_offline_install'))
        manager._execute.assert_called_once()
        self.assertEqual(self.repo.verify_all()['files'],4)
    def test_replacement_plan_stops_without_network_retry(self):
        manager,_=self.manager('Upgrading libc on root from 1 to 2...')
        with patch('modules.capture_services.openwrt.bundled_signal_packages.SignalBundleRepository',return_value=self.repo):
            with self.assertRaises(SignalError):manager.install_auto(self.device,None,Event(),uploader=Mock())
        manager.install_dependencies.assert_not_called()
        self.assertNotIn('router_signal_offline_install',[c.args[0] for c in manager._execute_stage.call_args_list])
        manager._execute.assert_called_once()
    def test_unmatched_or_corrupt_bundle_falls_back_before_install(self):
        for corrupt in (False,True):
            manager,after=self.manager();upload=Mock()
            if corrupt:(self.root/self.rows[0]['blob']).write_bytes(b'broken')
            device=self.device if corrupt else NS(**dict(vars(self.device),version='24.10.5'))
            with patch('modules.capture_services.openwrt.bundled_signal_packages.SignalBundleRepository',return_value=self.repo):
                self.assertEqual(manager.install_auto(device,None,Event(),uploader=upload),after)
            manager.install_dependencies.assert_called_once();upload.assert_not_called()
    def test_actual_retest_failure_is_not_success(self):
        manager,_=self.manager()
        missing=dict(lua=False,uci=True,ubus=True,jsonc=True,sha256sum=True,opkg=True,apk=False,root=True,overlay_kb=2048)
        manager.probe_dependencies.side_effect=[missing,missing]
        with patch('modules.capture_services.openwrt.bundled_signal_packages.SignalBundleRepository',return_value=self.repo):
            with self.assertRaises(SignalError):manager.install_auto(self.device,None,Event(),uploader=Mock())
        manager.install_dependencies.assert_not_called()

    def test_cancellation_after_last_upload_never_executes_install(self):
        manager,_=self.manager();event=Event();count=[]
        def upload(*args):
            count.append(1)
            if len(count)==4:event.set()
        with patch('modules.capture_services.openwrt.bundled_signal_packages.SignalBundleRepository',return_value=self.repo):
            with self.assertRaises(SignalError):manager.install_auto(self.device,None,event,uploader=upload)
        self.assertNotIn('router_signal_offline_install',[c.args[0] for c in manager._execute_stage.call_args_list])
        manager.install_dependencies.assert_not_called()

    def test_unlisted_resources_fail_verification(self):
        (self.root/'orphan.ipk').write_bytes(b'orphan')
        with self.assertRaises(SignalBundleUnavailable):self.repo.verify_all()


class ActualSignalAssetTests(unittest.TestCase):
    def root(self):return Path(__file__).resolve().parents[2]/'bin'/'openwrt_signal'
    def test_all_approved_profiles_resolve_without_network(self):
        repo=SignalBundleRepository(self.root())
        self.assertEqual(repo.verify_all(),dict(profiles=17,files=144,bytes=2683913))
        for profile in repo._catalog():
            device=NS(distribution='OpenWrt',package_manager='opkg',version=profile['version'],package_architecture=profile['architecture'])
            paths=repo.select(device,parse_installed('libc - 1'))
            self.assertEqual(len(paths),9)
    def test_release_assets_are_complete_and_match_source(self):
        import shutil
        from scripts.signal_bundle_assets import verify_signal_bundle_assets
        from scripts.release_resources import filter_resource_toc
        source=self.root().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            package=Path(temporary)
            target=package/'bin'/'openwrt_signal'
            shutil.copytree(self.root(),target)
            result=verify_signal_bundle_assets(package,source)
            self.assertEqual(result['files'],144)
            resources=[('bin/openwrt_signal/'+p.relative_to(target).as_posix(),str(p),'DATA') for p in target.rglob('*') if p.is_file()]
            self.assertEqual(len(filter_resource_toc(resources)),145)
            first=next((target/'objects').rglob('*.ipk'))
            first.write_bytes(b'corrupt')
            with self.assertRaises(SignalBundleUnavailable):verify_signal_bundle_assets(package,source)

    def test_2203_customer_uses_real_assets_without_network(self):
        repo=SignalBundleRepository(self.root())
        device=NS(distribution='OpenWrt',package_manager='opkg',version='22.03.7',package_architecture='mipsel_24kc')
        profile=next(p for p in repo._catalog() if (p['version'],p['architecture'])==('22.03.7','mipsel_24kc'))
        installed='libc - 1\n'+'\n'.join(p['name']+' - '+p['version'] for p in profile['packages'] if p['name']!='libuci-lua')
        paths=repo.select(device,parse_installed(installed))
        self.assertEqual(len(paths),1)
        self.assertTrue(paths[0].name.startswith('libuci-lua_'))
        manager,after=BundleTests().manager()
        stage=manager._execute_stage.side_effect
        manager._execute_stage.side_effect=lambda action,*args: installed if action=='router_signal_list_installed' else stage(action,*args)
        upload=Mock()
        with patch('modules.capture_services.openwrt.bundled_signal_packages.SignalBundleRepository',return_value=repo), \
                patch('modules.capture_services.openwrt.signal_manager.download_profile_packages',side_effect=AssertionError('network forbidden')):
            self.assertEqual(manager.install_auto(device,None,Event(),uploader=upload),after)
        manager.install_dependencies.assert_not_called()
        self.assertEqual(upload.call_count,1)
        self.assertEqual(Path(upload.call_args.args[0]),paths[0])

    def test_coverage_check_rejects_omitted_release_and_architecture(self):
        from scripts.signal_bundle_assets import verify_signal_bundle_coverage
        profiles=SignalBundleRepository(self.root())._catalog()
        verify_signal_bundle_coverage(profiles)
        for omitted in (('22.03.7',None),('22.03.7','mipsel_24kc')):
            incomplete=[p for p in profiles if not (p['version']==omitted[0] and (omitted[1] is None or p['architecture']==omitted[1]))]
            with self.subTest(omitted=omitted),self.assertRaisesRegex(ValueError,'22.03.7/mipsel_24kc'):
                verify_signal_bundle_coverage(incomplete)

    def test_preparation_rejects_incomplete_inventory_before_download(self):
        from scripts.prepare_signal_bundle import prepare
        with tempfile.TemporaryDirectory() as folder:
            inventory=Path(folder)/'inventory.json'
            inventory.write_text('{"profiles": []}',encoding='utf-8')
            target=Path(folder)/'bundle'
            with patch('scripts.prepare_signal_bundle.fetch_bytes',side_effect=AssertionError('network forbidden')):
                with self.assertRaisesRegex(ValueError,'Missing required signal profiles'):
                    prepare(inventory,target)
            self.assertFalse(target.exists())
