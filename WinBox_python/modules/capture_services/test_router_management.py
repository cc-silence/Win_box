"""Offline management and package safety tests."""
import hashlib
import io
import stat
import tarfile
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from .openwrt.router_management import RouterManagement
from .openwrt.compatible_tool import CompatibleToolInstaller, unpack_tool, archive_files
from .openwrt.signal_package_feed import DeviceProfile


def attributes(name, data):
    return NS(filename=name.rsplit('/',1)[-1],st_mode=stat.S_IFREG|0o644,st_size=len(data),st_mtime=1,st_uid=0,st_gid=0)

class File(io.BytesIO):
    def __init__(self,fs,name,mode):
        self.fs,self.name,self.mode=fs,name,mode
        if 'x' in mode and name in fs.files: raise FileExistsError(name)
        super().__init__(fs.files.get(name,b'') if 'r' in mode else b'')
        if 'w' in mode: fs.files[name]=b''
    def close(self):
        if not self.closed and 'w' in self.mode:self.fs.files[self.name]=self.getvalue()
        super().close()

class Files:
    def __init__(self):self.files={'/old':b'original'};self.dirs=set();self.modes={}
    def get_channel(self):return Mock()
    def open(self,name,mode):return File(self,name,mode)
    def lstat(self,name):
        if name == '/root' or name in self.dirs:
            return NS(st_mode=stat.S_IFDIR|self.modes.get(name,0o700),st_size=0,st_mtime=1,st_uid=0,st_gid=0)
        if name not in self.files:raise FileNotFoundError(name)
        info=attributes(name,self.files[name]);info.st_mode=stat.S_IFREG|self.modes.get(name,0o644)
        return info
    def chmod(self,path,mode):self.modes[path]=mode
    def normalize(self,path):return path
    def chown(self,*args):pass
    def mkdir(self,path,mode=0o755):self.dirs.add(path)
    def rmdir(self,path):self.dirs.remove(path)
    def remove(self,path):del self.files[path]
    def rename(self,source,dest):
        if dest in self.files:raise FileExistsError(dest)
        self.posix_rename(source,dest)
    def posix_rename(self,source,dest):self.files[dest]=self.files.pop(source)
    def listdir_iter(self,path,read_aheads=1):return iter([attributes(x,v) for x,v in self.files.items()])

class SSH:
    def __init__(self):self.fs=Files();self.connected=True;self.host_fingerprint='test';self._client=object()
    @contextmanager
    def transfer(self,*args,**kwargs):yield
    def open_sftp(self,*args,**kwargs):return self.fs

def archive(files):
    blob=io.BytesIO()
    with tarfile.open(fileobj=blob,mode='w:gz') as tar:
        for name,data in files.items():
            member=tarfile.TarInfo(name);member.size=len(data);tar.addfile(member,io.BytesIO(data))
    return blob.getvalue()

def package(arch='test',binary=b'\x7fELFtest',depends=''):
    control=('Package: hcxdumptool\nVersion: 6.3.5-1\nArchitecture: '+arch+'\nDepends: '+depends+'\n').encode()
    return archive({'debian-binary':b'2.0\n','control.tar.gz':archive({'control':control,'postinst':b'NEVER EXECUTE'}),'data.tar.gz':archive({'usr/bin/hcxdumptool':binary})})

class FileTests(unittest.TestCase):
    def setUp(self):
        self.ssh=SSH();self.manager=RouterManagement(self.ssh,Mock());self.cancel=Event()
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.source=Path(self.temp.name)/'source';self.source.write_bytes(b'new')
        self.expected=self.manager.identity(self.ssh.fs.lstat('/old'))
    def test_upload(self):
        self.manager.transfer_file(True,self.source,'/new',self.cancel,Mock())
        self.assertEqual(self.ssh.fs.files,{'/old':b'original','/new':b'new'})
    def test_existing_target_without_confirmation(self):
        with self.assertRaises(FileExistsError):self.manager.transfer_file(True,self.source,'/old',self.cancel,Mock())
        self.assertEqual(self.ssh.fs.files,{'/old':b'original'})
    def test_confirmed_replace(self):
        self.manager.transfer_file(True,self.source,'/old',self.cancel,Mock(),expected=self.expected)
        self.assertEqual(self.ssh.fs.files,{'/old':b'new'})
    def test_stale_target(self):
        with self.assertRaises(ValueError):self.manager.transfer_file(True,self.source,'/old',self.cancel,Mock(),expected=(0,0,0,0,0))
        self.assertEqual(self.ssh.fs.files,{'/old':b'original'})
    def test_cancel_upload(self):
        with self.assertRaises(InterruptedError):self.manager.transfer_file(True,self.source,'/old',self.cancel,lambda x:self.cancel.set(),expected=self.expected)
        self.assertEqual(self.ssh.fs.files,{'/old':b'original'})
    def test_failed_publish(self):
        self.ssh.fs.posix_rename=Mock(side_effect=OSError('unsupported'))
        with self.assertRaises(OSError):self.manager.transfer_file(True,self.source,'/old',self.cancel,Mock(),expected=self.expected)
        self.assertEqual(self.ssh.fs.files,{'/old':b'original'})
    def test_download(self):
        target=self.source.with_name('download')
        self.manager.transfer_file(False,target,'/old',self.cancel,Mock())
        self.assertEqual(target.read_bytes(),b'original')
    def test_download_preserves_existing(self):
        with self.assertRaises(FileExistsError):self.manager.transfer_file(False,self.source,'/old',self.cancel,Mock())
        self.assertEqual(self.source.read_bytes(),b'new')
    def test_cancel_download(self):
        target=self.source.with_name('download')
        with self.assertRaises(InterruptedError):self.manager.transfer_file(False,target,'/old',self.cancel,lambda x:self.cancel.set())
        self.assertFalse(target.exists())
        self.assertEqual(list(Path(self.temp.name).iterdir()),[self.source])
    def test_stale_delete(self):
        with self.assertRaises(ValueError):self.manager.mutate('delete','/old',self.cancel,expected=(0,0,0,0,0))
        self.assertIn('/old',self.ssh.fs.files)
    def test_root_delete(self):
        with self.assertRaises(ValueError):self.manager.mutate('delete','/',self.cancel)

class PackageTests(unittest.TestCase):
    def setUp(self):self.profile=DeviceProfile('23.05.5','test');self.metadata=NS(version='6.3.5-1')
    def test_extract_binary_only(self):self.assertEqual(unpack_tool(package(),self.metadata,self.profile)[0],b'\x7fELFtest')
    def test_arch_mismatch(self):
        with self.assertRaises(ValueError):unpack_tool(package('other'),self.metadata,self.profile)
    def test_non_elf(self):
        with self.assertRaises(ValueError):unpack_tool(package(binary=b'script'),self.metadata,self.profile)
    def test_traversal(self):
        with self.assertRaises(ValueError):archive_files(archive({'../bad':b'bad'}))
    def _installer(self,blob):
        ssh=SSH();runner=Mock();runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=0,stdout='65536',stderr='')
        old=(ssh._client,'/old');backend=NS(ssh_client=ssh,command_runner=runner,pmkid_capture=NS(tool_selection=old))
        installer=CompatibleToolInstaller(backend)
        installer.candidate=(self.profile,NS(version='6.3.5-1',url='mock',size=len(blob),sha256=hashlib.sha256(blob).hexdigest()),ssh.host_fingerprint,ssh._client)
        return installer,backend,old
    def test_failed_help_preserves_old(self):
        blob=package();installer,backend,old=self._installer(blob)
        with patch('modules.capture_services.openwrt.compatible_tool.fetch_bytes',return_value=blob),patch('modules.capture_services.openwrt.compatible_tool.read_hcx_capabilities',side_effect=ValueError('bad help')):
            with self.assertRaises(ValueError):installer.install(Event())
        self.assertEqual(backend.pmkid_capture.tool_selection,old)
        self.assertEqual(backend.ssh_client.fs.files,{'/old':b'original'})
        self.assertEqual(backend.ssh_client.fs.dirs,{'/root/.winbox-tools'})
    def test_hash_failure_never_uploads(self):
        installer,backend,old=self._installer(package())
        with patch('modules.capture_services.openwrt.compatible_tool.fetch_bytes',return_value=b'wrong'):
            with self.assertRaises(ValueError):installer.install(Event())
        self.assertEqual(backend.pmkid_capture.tool_selection,old)
        self.assertEqual(backend.ssh_client.fs.files,{'/old':b'original'})
        backend.command_runner.run.assert_not_called()


class QueueTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QApplication
        from .task_controller import CaptureTaskController
        from .router_management_service import RouterManagementService
        self.app=QApplication.instance() or QApplication([])
        class Owner(QObject):
            activityChanged=Signal()
            openwrtSnapshotChanged=Signal(object)
            settingsMessageGenerated=Signal(str,str)
            def __init__(owner):
                super().__init__();owner._shutting_down=False;owner.jobs={};owner.external_busy=False
                owner.task_controller=CaptureTaskController(owner)
                owner.openwrt_backend=NS(ssh_client=SSH(),command_runner=Mock(),pmkid_capture=NS(tool_selection=None))
            @property
            def is_busy(owner):return owner.external_busy or bool(owner.jobs) or owner.task_controller.busy
            def _start_openwrt_worker(owner,key,operation,event,success,**kwargs):
                owner.jobs[key]=(operation,event,success,kwargs)
        self.owner=Owner();self.service=RouterManagementService(self.owner)
    def test_local_list_reports_hidden_metadata(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp)/'.hidden').write_bytes(b'fixture')
            (Path(temp)/'visible').write_bytes(b'fixture')
            key=self.service.submit('local_list',path=temp)
            operation,event,success,options=self.owner.jobs[key]
            value=operation(event,Mock())
            entries={entry['name']:entry for entry in value['entries']}
            self.assertTrue(entries['.hidden']['hidden'])
            self.assertFalse(entries['visible']['hidden'])

    def test_write_waits_during_capture(self):
        self.owner.external_busy=True
        key=self.service.submit('mkdir',path='/new')
        self.assertEqual(len(self.service.queue),1)
        self.assertFalse(self.owner.jobs)
        self.owner.external_busy=False;self.service._drain()
        self.assertIn(key,self.owner.jobs)
    def test_browse_bypasses_waiting_writer(self):
        self.owner.external_busy=True
        self.service.submit('mkdir',path='/new')
        key=self.service.submit('list',path='/')
        self.assertIn(key,self.owner.jobs)
        self.assertEqual(len(self.service.queue),1)
        self.assertFalse(self.owner.task_controller.busy)
    def test_new_connection_cancels_waiting_write(self):
        failed=Mock();self.service.failed.connect(failed)
        self.owner.external_busy=True;key=self.service.submit('mkdir',path='/new')
        self.owner.openwrt_backend.ssh_client._client=object()
        self.owner.external_busy=False;self.service._drain()
        failed.assert_called_once()
        self.assertFalse(self.service.queue);self.assertFalse(self.owner.jobs)
    def test_queued_cancel(self):
        self.owner.external_busy=True;key=self.service.submit('mkdir',path='/new')
        self.service.cancel(key);self.assertFalse(self.service.queue)
    def test_shutdown_cancels_active_and_queue(self):
        key=self.service.submit('list',path='/')
        self.service.submit('mkdir',path='/new')
        self.owner._shutting_down=True;self.service.shutdown()
        self.assertTrue(self.owner.jobs[key][1].is_set());self.assertFalse(self.service.queue)
    def test_canceled_command_and_service_operations_are_rejected(self):
        for action in ('command','services','service'):
            with self.assertRaises(ValueError):self.service.submit(action)
        self.assertFalse(self.owner.jobs)
        self.assertFalse(self.service.queue)

    def test_queue_bound(self):
        self.owner.external_busy=True
        for i in range(32):self.service.submit('mkdir',path='/'+str(i))
        with self.assertRaises(RuntimeError):self.service.submit('mkdir',path='/overflow')


class InterfaceTests(unittest.TestCase):
    def test_pmkid_interface_created_managed_and_removed(self):
        from .openwrt.radio_session import OpenWrtRadioSession
        module='modules.capture_services.openwrt.radio_session'
        runner=Mock();runner.run.return_value=NS(exit_code=0,stdout='type managed',stderr='',cancelled=False,timed_out=False)
        session=OpenWrtRadioSession(runner)
        with patch(module+'.probe_monitor_capability',return_value=(True,'')),patch(module+'.require_idle_phy') as idle:
            record=session.create('test','phy0','2.4G',tool_managed=True)
            idle.assert_called_once()
        self.assertTrue(record.tool_managed)
        command=next(x.args[1] for x in runner.run.call_args_list if x.args[0]=='create_monitor')
        self.assertIn('type managed',command);self.assertNotIn('type monitor',command)
        self.assertFalse(session.recover()[0])
        session.restore();self.assertIsNone(session.record)
    def test_managed_create_failure_rolls_back(self):
        from .openwrt.radio_session import OpenWrtRadioSession
        module='modules.capture_services.openwrt.radio_session'
        runner=Mock()
        runner.run.side_effect=[NS(exit_code=0,stdout='',stderr='',cancelled=False,timed_out=False),NS(exit_code=1,stdout='',stderr='failed',cancelled=False,timed_out=False),NS(exit_code=0,stdout='',stderr='',cancelled=False,timed_out=False)]
        session=OpenWrtRadioSession(runner)
        with patch(module+'.probe_monitor_capability',return_value=(True,'')),patch(module+'.require_idle_phy'):
            with self.assertRaises(RuntimeError):session.create('test','phy0','2.4G',tool_managed=True)
        self.assertIsNone(session.record)
        self.assertEqual(runner.run.call_args.args[0],'remove_monitor')




class InstallationEdges(unittest.TestCase):
    def setUp(self):
        blob=package()
        self.blob=blob;self.ssh=SSH()
        self.runner=Mock();self.runner.run.return_value=NS(cancelled=False,timed_out=False,exit_code=0,stdout='65536',stderr='')
        self.old=(self.ssh._client,'/old')
        self.backend=NS(ssh_client=self.ssh,command_runner=self.runner,pmkid_capture=NS(tool_selection=self.old),snapshot=NS(device=NS(version='23.05.5',package_architecture='test',package_manager='opkg')))
        self.installer=CompatibleToolInstaller(self.backend)
        self.installer.candidate=(DeviceProfile('23.05.5','test'),NS(version='6.3.5-1',url='mock',size=len(blob),sha256=hashlib.sha256(blob).hexdigest()),self.ssh.host_fingerprint,self.ssh._client)
    def test_success_activates_only_after_self_check(self):
        capability=Mock(version='6.3.5')
        with patch('modules.capture_services.openwrt.compatible_tool.fetch_bytes',return_value=self.blob),patch('modules.capture_services.openwrt.compatible_tool.read_hcx_capabilities',return_value=capability):
            result=self.installer.install(Event())
        self.assertEqual(self.ssh.fs.files['/old'],b'original')
        self.assertTrue(result['path'].startswith('/root/.winbox-tools/tool-'))
        self.assertEqual(self.backend.pmkid_capture.tool_selection,(self.ssh._client,result['path']))
        self.assertEqual(capability.capture_options.call_count,2)
    def test_changed_connection_rejects_before_download(self):
        self.ssh._client=object()
        with patch('modules.capture_services.openwrt.compatible_tool.fetch_bytes') as fetch:
            with self.assertRaises(RuntimeError):self.installer.install(Event())
        fetch.assert_not_called();self.assertEqual(self.ssh.fs.files,{'/old':b'original'})
    def test_cancel_during_upload_keeps_old(self):
        event=Event()
        original_open=self.ssh.fs.open
        def open_file(name,mode):
            handle=original_open(name,mode)
            if mode=='wx':event.set()
            return handle
        self.ssh.fs.open=open_file
        with patch('modules.capture_services.openwrt.compatible_tool.fetch_bytes',return_value=self.blob):
            with self.assertRaises(InterruptedError):self.installer.install(event)
        self.assertEqual(self.backend.pmkid_capture.tool_selection,self.old)
        self.assertEqual(self.ssh.fs.files,{'/old':b'original'})
        self.assertEqual(self.ssh.fs.dirs,{'/root/.winbox-tools'})
    def test_missing_dependency_does_not_upgrade_system(self):
        blob=package(depends='libpcap (>= 1.0)')
        item=list(self.installer.candidate)
        item[1]=NS(version='6.3.5-1',url='mock',size=len(blob),sha256=hashlib.sha256(blob).hexdigest())
        self.installer.candidate=tuple(item)
        self.runner.run.return_value=NS(exit_code=0,stdout='',stderr='',cancelled=False,timed_out=False)
        with patch('modules.capture_services.openwrt.compatible_tool.fetch_bytes',return_value=blob):
            with self.assertRaises(RuntimeError):self.installer.install(Event())
        self.assertEqual(self.ssh.fs.files,{'/old':b'original'})
        self.assertEqual(self.runner.run.call_args.args[0],'compatible_dependency_check')
        self.assertNotIn('install',self.runner.run.call_args.args[1])
    def test_no_matching_supported_package(self):
        with patch('modules.capture_services.openwrt.compatible_tool.fetch_index',return_value={'hcxdumptool':NS(version='6.2.7-1')}):
            with self.assertRaises(RuntimeError):self.installer.check(Event())
        self.assertIsNone(self.installer.candidate)
        self.assertEqual(self.backend.pmkid_capture.tool_selection,self.old)
    def test_network_failure_does_not_claim_package_absent(self):
        with patch('modules.capture_services.openwrt.compatible_tool.fetch_index',return_value={}):
            with self.assertRaisesRegex(RuntimeError,'无法读取'):
                self.installer.check(Event())
        self.assertEqual(self.ssh.fs.files,{'/old':b'original'})




class FinalBoundaryTests(unittest.TestCase):
    def test_custom_output_limit_closes_only_its_channel(self):
        from .openwrt.command_runner import OpenWrtCommandRunner
        channel=Mock();channel.exit_status_ready.return_value=False;channel.recv_ready.return_value=True
        channel.recv.return_value=b'x'*128
        ssh=Mock();ssh.connected=True;ssh.exec_command.return_value=(Mock(),Mock(),Mock(),channel)
        with self.assertRaises(ValueError):OpenWrtCommandRunner(ssh).run('router_custom_command','yes',1,output_limit=64)
        channel.close.assert_called_once();ssh.close.assert_not_called()
    def test_sftp_only_result_preserves_other_dependencies(self):
        from .dependency_service import OpenWrtDependencyService
        from .openwrt.models import OpenWrtSessionSnapshot,OpenWrtDeviceInfo,DependencyInfo,DependencyState
        original=DependencyInfo('scan','scan',DependencyState.READY)
        sftp=DependencyInfo('sftp','sftp',DependencyState.READY)
        backend=NS(snapshot=OpenWrtSessionSnapshot(device=OpenWrtDeviceInfo(sftp_available=False),dependencies=(original,)))
        service=NS(owner=NS(openwrt_backend=backend),_install_succeeded=Mock())
        OpenWrtDependencyService._sftp_install_succeeded(service,(DependencyInfo('scan','scan',DependencyState.DISABLED),sftp))
        self.assertEqual(service._install_succeeded.call_args.args[0],(original,sftp))
        self.assertTrue(backend.snapshot.device.sftp_available)
    def test_file_privacy_keeps_actual_target_and_numeric_sort(self):
        from PySide6.QtCore import QObject,Signal,Qt
        from PySide6.QtWidgets import QApplication,QWidget
        from modules.display_privacy import DisplayPrivacy
        from modules.main_pages.packet_capture.openwrt.router_files_page import RouterFilesPage
        app=QApplication.instance() or QApplication([])
        class Fake(QObject):
            completed=Signal(str,object);failed=Signal(str,str);progress=Signal(str,object)
            def __init__(owner):super().__init__();owner.manager=NS(ssh=NS(connected=False));owner.cancel=Mock()
        parent=QWidget();parent.display_privacy=DisplayPrivacy(parent)
        parent.display_privacy.register_values(('fixture-ssid',))
        window=RouterFilesPage(Fake(),parent=parent)
        self.addCleanup(parent.deleteLater)
        entries=[dict(name='fixture-ssid.cap',path='/fixture-ssid.cap',size=11,mode=stat.S_IFREG|0o644,modified=1,identity=(0,11,1,0,0)),dict(name='other.cap',path='/other.cap',size=2,mode=stat.S_IFREG|0o644,modified=1,identity=(0,2,1,0,0))]
        window.pending['key']='remote';window._completed('key',dict(path='/',entries=entries))
        window.remote_tree.sortItems(1,Qt.AscendingOrder)
        self.assertEqual(window.remote_tree.topLevelItem(0).data(0,Qt.UserRole)['size'],2)
        parent.display_privacy.set_enabled(True)
        item=window.remote_tree.topLevelItem(1)
        self.assertNotIn('fixture-ssid',item.text(0));self.assertNotIn('fixture-ssid',item.toolTip(0))
        self.assertEqual(item.data(0,Qt.UserRole)['path'],'/fixture-ssid.cap')
        parent.display_privacy.set_enabled(False)
        self.assertEqual(item.text(0),'fixture-ssid.cap')


class CorrectedLayoutTests(unittest.TestCase):
    def test_file_page_is_embedded_and_no_removed_controls(self):
        from PySide6.QtCore import QObject,Signal
        from PySide6.QtWidgets import QApplication,QWidget
        from modules.main_pages.packet_capture.openwrt.router_files_page import RouterFilesPage
        app=QApplication.instance() or QApplication([])
        class Fake(QObject):
            completed=Signal(str,object);failed=Signal(str,str);progress=Signal(str,object)
            def __init__(owner):super().__init__();owner.manager=NS(ssh=NS(connected=False));owner.submit=Mock();owner.cancel=Mock()
        parent=QWidget();service=Fake();page=RouterFilesPage(service,parent=parent)
        self.addCleanup(parent.deleteLater)
        self.assertFalse(page.isWindow())
        self.assertEqual(page.local_path.objectName(),"captureLineEdit")
        self.assertEqual(page.remote_path.objectName(),"captureLineEdit")
        self.assertFalse(hasattr(page,'command_edit'));self.assertFalse(hasattr(page,'service_tree'));self.assertFalse(hasattr(page,'tabs'))
        service.submit.assert_not_called()
        self.assertTrue(all(button.objectName()=='routerFileToolButton' for button in page.buttons))
        page.dispose()
    def test_canceled_features_have_no_backend_entrypoints(self):
        manager=RouterManagement(SSH(),Mock())
        self.assertFalse(hasattr(manager,'command'));self.assertFalse(hasattr(manager,'services'));self.assertFalse(hasattr(manager,'service_action'))
