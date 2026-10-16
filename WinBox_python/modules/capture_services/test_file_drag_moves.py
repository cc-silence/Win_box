"""文件夹拖放离线回归；本地只操作自建临时文件，路由器使用内存替身。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock,patch
import unittest
from PySide6.QtCore import Qt,QMimeData
from PySide6.QtWidgets import QApplication
from modules.platform_services.local_file_move import move_local
from modules.capture_services.router_file_move import move_remote
from modules.capture_services.router_file_batch import run_file_batch
from modules.capture_services import test_router_management as management
from modules.main_pages.packet_capture.openwrt import test_router_files_navigation as navigation
from modules.main_pages.packet_capture.openwrt.file_drop_actions import handle_file_drop
from modules.main_pages.packet_capture.openwrt.router_file_widgets import FileDragMixin


def identity(path):
    info=path.lstat()
    return (info.st_mode,info.st_size,info.st_mtime,info.st_uid,info.st_gid)


class LocalMoveTests(unittest.TestCase):
    def test_multi_file_and_nonempty_folder_move(self):
        with TemporaryDirectory() as root:
            parent=Path(root);folder=parent/'destination';folder.mkdir()
            first=parent/'a';first.write_bytes(b'a')
            directory=parent/'source';directory.mkdir();(directory/'child').write_bytes(b'child')
            folder_expected=identity(folder)
            jobs=[dict(operation='local_move',name=p.name,size=1,arguments=dict(path=str(p),parent=root,
                folder=str(folder),expected=identity(p),folder_expected=folder_expected)) for p in (first,directory)]
            result=run_file_batch(None,jobs,Event(),Mock(),lambda:True)
            self.assertFalse(result['error']);self.assertEqual(len(result['results']),2)
            self.assertEqual((folder/'a').read_bytes(),b'a')
            self.assertEqual((folder/'source'/'child').read_bytes(),b'child')
            self.assertFalse(first.exists());self.assertFalse(directory.exists())

    def test_collision_cancel_stale_and_self_never_move(self):
        with TemporaryDirectory() as root:
            parent=Path(root);folder=parent/'destination';folder.mkdir()
            source=parent/'a';source.write_bytes(b'original');(folder/'a').write_bytes(b'keep')
            args=dict(path=str(source),parent=root,folder=str(folder),expected=identity(source),folder_expected=identity(folder),cancel=Event())
            with self.assertRaises(FileExistsError):move_local(**args)
            self.assertEqual(source.read_bytes(),b'original');self.assertEqual((folder/'a').read_bytes(),b'keep')
            args['folder']=str(source)
            with self.assertRaises(ValueError):move_local(**args)
            args['folder']=str(folder);args['expected']=(0,)*5
            with self.assertRaises(ValueError):move_local(**args)

    def test_cancel_before_move_preserves_source(self):
        with TemporaryDirectory() as root:
            source=Path(root)/'a';source.write_bytes(b'a');folder=Path(root)/'destination';folder.mkdir()
            cancel=Event();cancel.set()
            with self.assertRaises(InterruptedError):
                move_local(str(source),root,str(folder),identity(source),identity(folder),cancel)
            self.assertTrue(source.exists())

    def test_batch_partial_conflict_preserves_completed_moves(self):
        with TemporaryDirectory() as root:
            parent=Path(root);folder=parent/'destination';folder.mkdir()
            sources=[parent/'a',parent/'b']
            for path in sources:path.write_bytes(b'original')
            (folder/'b').write_bytes(b'keep');snapshot=identity(folder)
            jobs=[dict(operation='local_move',name=p.name,size=1,arguments=dict(path=str(p),parent=root,
                folder=str(folder),expected=identity(p),folder_expected=snapshot)) for p in sources]
            result=run_file_batch(None,jobs,Event(),Mock(),lambda:True)
            self.assertEqual(len(result['results']),1);self.assertTrue(result['error'])
            self.assertTrue((folder/'a').exists());self.assertTrue(sources[1].exists())
            self.assertEqual((folder/'b').read_bytes(),b'keep')


class RemoteMoveTests(unittest.TestCase):
    def setUp(self):
        self.ssh=management.SSH();self.fs=self.ssh.fs
        self.fs.dirs.update({'/','/root/destination'})
        self.fs.files['/root/a']=b'a'
        self.manager=management.RouterManagement(self.ssh,Mock())
        self.args=dict(path='/root/a',parent='/root',folder='/root/destination',
            expected=self.manager.identity(self.fs.lstat('/root/a')),
            folder_expected=self.manager.identity(self.fs.lstat('/root/destination')),cancel=Event())

    def test_standard_sftp_rename_moves_without_posix_overwrite(self):
        with patch.object(self.fs,'rename',wraps=self.fs.rename) as rename:
            self.assertEqual(move_remote(self.manager,**self.args),'/root/destination/a')
        rename.assert_called_once_with('/root/a','/root/destination/a')
        self.assertNotIn('/root/a',self.fs.files);self.assertEqual(self.fs.files['/root/destination/a'],b'a')

    def test_collision_keeps_both_files(self):
        self.fs.files['/root/destination/a']=b'keep'
        with self.assertRaises(FileExistsError):move_remote(self.manager,**self.args)
        self.assertEqual(self.fs.files['/root/destination/a'],b'keep');self.assertIn('/root/a',self.fs.files)

    def test_stale_cancel_outside_and_self_refused(self):
        for changes in (dict(expected=(0,)*5),dict(folder='/elsewhere'),dict(folder='/root/a')):
            args=dict(self.args,**changes)
            with self.assertRaises(ValueError):move_remote(self.manager,**args)
        self.args['cancel'].set()
        with self.assertRaises(InterruptedError):move_remote(self.manager,**self.args)
        self.assertIn('/root/a',self.fs.files)


class DropPageTests(unittest.TestCase):
    setUp=navigation.FileNavigationTests.setUp
    tearDown=navigation.FileNavigationTests.tearDown
    entry=staticmethod(navigation.FileNavigationTests.entry)
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_same_pane_multi_move_exact_target_and_confirmation(self):
        for remote in (False,True):
            entries=[self.entry('a'),self.entry('b')]
            folder=self.entry('destination',directory=True)
            self.page._confirm=Mock(return_value=False)
            calls=len(self.service.calls)
            handle_file_drop(self.page,remote,remote,entries,folder)
            self.assertEqual(len(self.service.calls),calls)
            self.page._confirm.return_value=True
            handle_file_drop(self.page,remote,remote,entries,folder)
            key,action,args=self.service.calls[-1]
            self.assertEqual(action,'file_batch');self.assertEqual(len(args['jobs']),2)
            for job in args['jobs']:
                self.assertEqual(job['operation'],'remote_move' if remote else 'local_move')
                self.assertEqual(job['arguments']['folder'],folder['path'])

    def test_cross_pane_target_folder_routes_upload_and_download(self):
        self.page._transfer=Mock();entries=[self.entry('a'),self.entry('b')]
        folder=self.entry('destination',directory=True)
        for source_remote in (False,True):
            handle_file_drop(self.page,source_remote,not source_remote,entries,folder)
            self.page._transfer.assert_called_with(source_remote,entries,destination=folder['path'])

    def test_self_and_blank_same_pane_do_not_submit(self):
        folder=self.entry('destination',directory=True);calls=len(self.service.calls)
        handle_file_drop(self.page,False,False,[folder],folder)
        handle_file_drop(self.page,False,False,[self.entry('a')],None)
        self.assertEqual(len(self.service.calls),calls)

    def test_views_allow_both_sides_to_drag_and_drop(self):
        for remote in (False,True):
            for view in self.page._views[remote][1:]:
                self.assertTrue(view.dragEnabled());self.assertTrue(view.acceptDrops())

    def test_same_pane_folder_drop_uses_move_action_and_rejects_foreign_source(self):
        source=self.page.local_tree;entries=[self.entry('a'),self.entry('b')]
        folder=self.entry('destination',directory=True)
        self.page._drag_file=('fixture',entries,source)
        mime=QMimeData();mime.setData(FileDragMixin.MIME,b'fixture')
        event=Mock();event.source.return_value=source;event.mimeData.return_value=mime
        with patch.object(source,'_drop_folder',return_value=folder):
            self.page._confirm=Mock(return_value=True);source.dropEvent(event)
        event.setDropAction.assert_called_with(Qt.MoveAction)
        self.assertEqual(self.service.calls[-1][1],'file_batch')
        event.source.return_value=Mock();self.assertFalse(source.can_drop(event))

    def test_single_cross_upload_and_download_use_dropped_folder(self):
        self.page._confirm=Mock(return_value=True)
        for download,destination in ((False,'/root/destination'),(True,'C:/fixture/destination')):
            entry=self.entry('a')
            self.page._transfer(download,entry,destination=destination)
            key,action,args=self.service.calls[-1]
            self.assertEqual(action,'download' if download else 'upload')
            expected=str(Path(destination)/'a') if download else destination+'/a'
            self.assertEqual(args['local' if download else 'remote'],expected)
