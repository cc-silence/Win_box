"""文件夹复制与断连快照离线验收，不连接真实设备。"""
import os,stat,tempfile,time,unittest
from pathlib import Path
from contextlib import contextmanager
from threading import Event,Thread
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from PySide6.QtCore import QObject,Signal,QEvent
from PySide6.QtWidgets import QApplication
from .openwrt.router_management import RouterManagement
from .openwrt.router_directory_transfer import transfer_directory
from .router_connection_state import RouterConnectionState
from .router_file_batch import run_file_batch
from .openwrt.models import OpenWrtSessionSnapshot,OpenWrtConnectionState
from .openwrt.ssh_client import OpenWrtSshClient

class Files:
    def __init__(self,root):self.root=Path(root);self.links=set()
    def path(self,path):return self.root.joinpath(*str(path).strip('/').split('/'))
    def lstat(self,path):
        p=self.path(path);info=p.lstat()
        return NS(filename=p.name,st_mode=stat.S_IFLNK|0o777 if str(path) in self.links else info.st_mode,st_size=info.st_size,st_mtime=info.st_mtime,st_uid=info.st_uid,st_gid=info.st_gid)
    def listdir_iter(self,path,read_aheads=1):
        return iter(self.lstat(str(path).rstrip('/')+'/'+p.name) for p in self.path(path).iterdir())
    def get_channel(self):return Mock()
    def mkdir(self,path):self.path(path).mkdir()
    def rmdir(self,path):self.path(path).rmdir()
    def remove(self,path):self.path(path).unlink()
    def rename(self,source,dest):
        if self.path(dest).exists():raise FileExistsError(dest)
        self.path(source).rename(self.path(dest))
    def open(self,path,mode):return self.path(path).open('xb' if 'x' in mode else mode)
    def chmod(self,path,mode):pass
    def chown(self,path,*args):pass

class SSH:
    def __init__(self,root):self.fs=Files(root);self.connected=True;self.host_fingerprint='test';self._client=object()
    @contextmanager
    def transfer(self,*args,**kwargs):yield
    def open_sftp(self,*args,**kwargs):return self.fs

class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.remote=self.base/'remote';self.remote.mkdir();(self.remote/'root').mkdir()
        self.local=self.base/'local';self.local.mkdir()
        self.ssh=SSH(self.remote);self.manager=RouterManagement(self.ssh,Mock());self.cancel=Event()
    def source(self):
        root=self.local/'source';root.mkdir();(root/'empty').mkdir();(root/'nested').mkdir()
        (root/'nested'/'file.txt').write_bytes(b'test'*40000);(root/'zero.txt').write_bytes(b'')
        return root
    def test_nested_empty_upload_and_download_preserve_bytes(self):
        root=self.source();report=Mock()
        result=transfer_directory(self.manager,True,root,'/root/copied',self.cancel,report)
        self.assertEqual(result,'/root/copied')
        self.assertEqual((self.remote/'root/copied/nested/file.txt').read_bytes(),(root/'nested/file.txt').read_bytes())
        self.assertTrue((self.remote/'root/copied/empty').is_dir())
        self.assertEqual(report.call_args.args[0]['completed'],160000)
        target=self.local/'download'
        transfer_directory(self.manager,False,target,'/root/copied',self.cancel,Mock())
        self.assertEqual((target/'nested/file.txt').read_bytes(),(root/'nested/file.txt').read_bytes())
        self.assertTrue((target/'empty').is_dir())
        self.assertFalse(list(self.local.glob('*.winbox-*')))
    def test_existing_destinations_preserved(self):
        root=self.source();(self.remote/'root/copied').mkdir();(self.remote/'root/copied/old').write_bytes(b'old')
        with self.assertRaises(FileExistsError):transfer_directory(self.manager,True,root,'/root/copied',self.cancel,Mock())
        with self.assertRaises(FileExistsError):transfer_directory(self.manager,False,root,'/root/copied',self.cancel,Mock())
        self.assertEqual((self.remote/'root/copied/old').read_bytes(),b'old')
    def test_cancel_cleans_only_owned_staging(self):
        root=self.source();(self.remote/'root/sentinel').write_bytes(b'old')
        def progress(value):
            if value['completed']>0:self.cancel.set()
        with self.assertRaises(InterruptedError):transfer_directory(self.manager,True,root,'/root/copied',self.cancel,progress)
        self.assertEqual([p.name for p in (self.remote/'root').iterdir()],['sentinel'])
    def test_download_cancel_cleans_staging(self):
        root=self.source();transfer_directory(self.manager,True,root,'/root/copied',self.cancel,Mock())
        def progress(value):
            if value['completed']>0:self.cancel.set()
        with self.assertRaises(InterruptedError):transfer_directory(self.manager,False,self.local/'download','/root/copied',self.cancel,progress)
        self.assertEqual([p.name for p in self.local.iterdir()],['source'])
    def test_publish_failure_cleans_staging_and_preserves_source(self):
        root=self.source()
        with patch.object(self.ssh.fs,'rename',side_effect=OSError('publish failed')):
            with self.assertRaises(OSError):transfer_directory(self.manager,True,root,'/root/copied',self.cancel,Mock())
        self.assertFalse(list((self.remote/'root').iterdir()));self.assertTrue((root/'nested/file.txt').is_file())
    def test_remote_links_and_windows_names_rejected_before_writes(self):
        root=self.source();transfer_directory(self.manager,True,root,'/root/copied',self.cancel,Mock())
        self.ssh.fs.links.add('/root/copied/nested/file.txt')
        with self.assertRaises(ValueError):transfer_directory(self.manager,False,self.local/'download','/root/copied',self.cancel,Mock())
        self.assertFalse((self.local/'download').exists());self.ssh.fs.links.clear()
        with patch.object(self.manager,'list_directory',return_value=dict(entries=[dict(name='CON')])):
            with self.assertRaises(ValueError):transfer_directory(self.manager,False,self.local/'download','/root/copied',self.cancel,Mock())
        self.assertFalse(list(self.local.glob('*.winbox-*')))
    def test_entry_budget_before_writes(self):
        root=self.source()
        with patch('modules.capture_services.openwrt.router_directory_transfer.MAX_ENTRIES',1):
            with self.assertRaises(ValueError):transfer_directory(self.manager,True,root,'/root/copied',self.cancel,Mock())
        self.assertFalse(list((self.remote/'root').iterdir()))
    def test_changed_source_never_publishes(self):
        root=self.source()
        def progress(value):
            if value['completed']>0:(root/'added').write_bytes(b'change')
        with self.assertRaises(ValueError):transfer_directory(self.manager,True,root,'/root/copied',self.cancel,progress)
        self.assertFalse(list((self.remote/'root').iterdir()))
    def test_mixed_batch_preserves_completed_file_on_folder_failure(self):
        root=self.source();(self.remote/'root/existing').mkdir()
        jobs=[dict(operation='upload',name='zero.txt',size=0,arguments=dict(local=str(root/'zero.txt'),remote='/root/zero.txt')),
              dict(operation='upload_directory',name='existing',size=0,arguments=dict(local=str(root),remote='/root/existing'))]
        value=run_file_batch(self.manager,jobs,self.cancel,Mock(),lambda:True)
        self.assertEqual(value['results'],['/root/zero.txt']);self.assertTrue(value['error'])
    def test_connection_replacement_does_not_clean_new_device(self):
        root=self.source()
        def progress(value):
            if value['completed']>0:self.ssh._client=object()
        with self.assertRaises(RuntimeError) as error:transfer_directory(self.manager,True,root,'/root/copied',self.cancel,progress)
        self.assertIn('.winbox-',str(error.exception));self.assertFalse((self.remote/'root/copied').exists())

class ConnectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def owner(self):
        class Owner(QObject):
            openwrtSnapshotChanged=Signal(object);settingsMessageGenerated=Signal(str,str)
        owner=Owner();owner.openwrt_backend=NS(ssh_client=NS(connected=True,_client=object()),snapshot=OpenWrtSessionSnapshot(connection_state=OpenWrtConnectionState.CONNECTED))
        observer=RouterConnectionState(owner);return owner,observer
    def test_shared_disconnect_state_is_published_once(self):
        owner,observer=self.owner();states=[];owner.openwrtSnapshotChanged.connect(states.append)
        owner.openwrt_backend.ssh_client.connected=False;observer.reconcile();observer.reconcile()
        self.assertEqual(len(states),1);self.assertEqual(states[0].connection_state,OpenWrtConnectionState.DISCONNECTED)
        owner.deleteLater();self.app.sendPostedEvents(None,QEvent.DeferredDelete)
    def test_invalidation_event_synchronizes_shared_snapshot(self):
        owner,observer=self.owner()
        ssh=OpenWrtSshClient();client=Mock();ssh._client=client
        owner.openwrt_backend.ssh_client=ssh
        observer.deleteLater();self.app.sendPostedEvents(None,QEvent.DeferredDelete)
        observer=RouterConnectionState(owner)
        ssh._invalidate(client,'failure')
        self.app.processEvents()
        self.assertEqual(owner.openwrt_backend.snapshot.connection_state,OpenWrtConnectionState.DISCONNECTED)
        owner.deleteLater();self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_old_connection_event_does_not_override_new_login(self):
        owner,observer=self.owner();observer._lost(object())
        self.assertEqual(owner.openwrt_backend.snapshot.connection_state,OpenWrtConnectionState.CONNECTED)
        owner.deleteLater();self.app.sendPostedEvents(None,QEvent.DeferredDelete)
    def test_real_transport_thread_exit_emits_connection_event(self):
        ssh=OpenWrtSshClient();client=Mock();ssh._client=client;ended=Event();received=Event()
        transport=Thread(target=ended.wait);transport.start()
        ssh.connection_lost_callback=lambda value:received.set() if value is client else None
        ssh._watch_transport(client,transport);self.assertFalse(received.is_set())
        ended.set();transport.join(1);self.assertTrue(received.wait(1))
    def test_old_transport_exit_is_ignored(self):
        ssh=OpenWrtSshClient();client=Mock();ssh._client=client;ended=Event();received=Event()
        transport=Thread(target=ended.wait);transport.start();ssh.connection_lost_callback=lambda value:received.set()
        ssh._watch_transport(client,transport);ssh._client=Mock();ended.set();transport.join(1)
        self.assertFalse(received.wait(.05))

if __name__=='__main__':unittest.main()
