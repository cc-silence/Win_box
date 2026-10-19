"""分类树、拖放和原生清理回归；所有清理使用替身或临时目录。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import ctypes as C
import json
from contextlib import contextmanager
from pathlib import Path
import tempfile
import time
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtCore import Qt, QMimeData, QUrl, QPoint, QPointF
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication
from modules import resources_rc
from modules.main_pages.system_cleanup_page import SystemCleanupPage
from modules.main_pages.custom_cleanup_paths_dialog import CustomCleanupPathsDialog
from modules.cleanup_services.custom_paths import CustomCleanupPaths
from modules.config_services.config_store import ConfigPair
from modules.cleanup_services.catalog import SPECS
from modules.cleanup_services.engine import CleanupEngine
from modules.cleanup_services.system_adapter import SystemCleanupAdapter
from modules.platform_services import volume_cleanup_native as native


class InterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_tree_total_group_partial_and_busy_read_only(self):
        page=SystemCleanupPage()
        try:
            tree=page.table
            self.assertEqual(len(tree.items),len(SPECS))
            self.assertEqual(tree.root.childCount(),7)
            tree.root.setCheckState(0,Qt.Checked)
            self.assertEqual(set(tree.checked_keys()),{s.key for s in SPECS})
            tree.items['edge'].setCheckState(0,Qt.Unchecked)
            self.assertEqual(tree.root.checkState(0),Qt.PartiallyChecked)
            browser=tree.items['edge'].parent()
            self.assertEqual(browser.checkState(0),Qt.PartiallyChecked)
            browser.setCheckState(0,Qt.Unchecked)
            self.assertTrue(all(browser.child(i).checkState(0)==Qt.Unchecked for i in range(browser.childCount())))
            tree.set_editable(False)
            self.assertTrue(tree.isEnabled())
            self.assertTrue(tree.items['edge'].flags() & Qt.ItemIsEnabled)
            self.assertFalse(tree.root.flags() & Qt.ItemIsUserCheckable)
            tree.set_editable(True)
            tree.select_all(False)
            self.assertEqual(tree.checked_keys(),[])
        finally:
            page.controller.dispose();page.close();page.deleteLater()

    def test_actual_multi_directory_drop_validates_and_cancel_does_not_save(self):
        with tempfile.TemporaryDirectory(prefix='winbox-drop-test-') as tmp:
            root=Path(tmp);a=root/'a';b=root/'b';a.mkdir();b.mkdir()
            file=root/'keep.txt';file.write_bytes(b'keep')
            manager=CustomCleanupPaths(ConfigPair(root/'config/primary.json',root/'config/mirror.json'))
            dialog=CustomCleanupPathsDialog(manager)
            mime=QMimeData();mime.setUrls([QUrl.fromLocalFile(str(v)) for v in (a,b,a,file)])
            enter=QDragEnterEvent(QPoint(8,8),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier)
            QApplication.sendEvent(dialog.table.viewport(),enter)
            self.assertTrue(enter.isAccepted())
            drop=QDropEvent(QPointF(8,8),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier)
            QApplication.sendEvent(dialog.table.viewport(),drop)
            self.assertTrue(drop.isAccepted())
            self.assertEqual(dialog.table.rowCount(),2)
            self.assertTrue(dialog.error.text())
            self.assertTrue(file.exists())
            self.assertEqual(manager.load(),[])
            dialog.reject();dialog.deleteLater()
            self.assertEqual(manager.load(),[])
            second=CustomCleanupPathsDialog(manager)
            second.add_paths([str(a),str(b)])
            second.table.item(1,0).setCheckState(Qt.Unchecked)
            second.accept();second.deleteLater()
            self.assertEqual([e['enabled'] for e in manager.load()],[True,False])

    def test_native_system_adapter_scan_and_clean_in_engine(self):
        spec=next(s for s in SPECS if s.key=='delivery_cache')
        engine=CleanupEngine({spec.key:()}, {},system=SystemCleanupAdapter())
        snapshot=dict(count=0,size=50,actionable=True,clsid='test',volume='C:')
        try:
            with patch('modules.cleanup_services.engine.SPECS',(spec,)), patch('modules.platform_services.volume_cleanup_worker.run_volume_cleanup',side_effect=[snapshot,dict(count=0,size=40,note='native')]) as run:
                scan=engine.scan(Event(),lambda _:None)
                self.assertTrue(scan[spec.key]['count_unknown'])
                self.assertEqual(scan[spec.key]['size'],50)
                result=engine.clean([spec.key],Event(),lambda _:None)
                self.assertEqual((result['processed'],result['total'],result['size']),(1,1,40))
                self.assertEqual(run.call_args.args[2],snapshot)
        finally:engine.close()


    def test_unselected_system_handler_is_not_scanned(self):
        adapter=SystemCleanupAdapter(enabled_keys=['user_temp'])
        spec=next(s for s in SPECS if s.key=='system_updates')
        with patch('modules.platform_services.volume_cleanup_worker.run_volume_cleanup') as run:
            result=adapter.scan(spec,SimpleNamespace(),Event(),time.monotonic()+5)
            self.assertTrue(result['pending'])
            self.assertEqual(result['size'],0)
            run.assert_not_called()


class NativeTests(unittest.TestCase):
    @contextmanager
    def handler(self, size=80, extended=True):
        state=SimpleNamespace(size=size,flags=[],purged=[],released=[],abort=False)
        ole=MagicMock();ole.CoInitializeEx.return_value=0
        def create(clsid,unused,context,iid,output):
            C.cast(output,C.POINTER(native.PTR))[0]=native.PTR(123)
            return 0
        ole.CoCreateInstance.side_effect=create
        def dispatch(pointer,slot,result,*arguments):
            def call(this,*args):
                if slot==0:
                    if extended:
                        C.cast(args[1],C.POINTER(native.PTR))[0]=native.PTR(124)
                        return 0
                    return -2147467262
                if slot in (3,8):
                    state.flags.append(C.cast(args[-1],C.POINTER(native.W.DWORD)).contents.value)
                    return 0
                if slot==4:
                    C.cast(args[0],C.POINTER(native.U64)).contents.value=state.size
                    return 0
                if slot==5:
                    state.purged.append(args[0])
                    callback=args[1]
                    table=C.cast(callback,C.POINTER(C.POINTER(native.PTR))).contents
                    fn=C.WINFUNCTYPE(native.HR,native.PTR,native.U64,native.U64,native.W.DWORD,native.W.LPCWSTR)(table[4])
                    code=fn(callback,40,0,1,None)
                    return -2147467260 if state.abort else code
                if slot==2:
                    state.released.append(this)
                return 0
            return call
        key=MagicMock();key.__enter__.return_value=55
        with patch.object(native.C,'OleDLL',return_value=ole), patch.object(native.C.windll.shell32,'IsUserAnAdmin',return_value=True), patch.object(native.winreg,'OpenKey',return_value=key), patch.object(native.winreg,'QueryValueEx',return_value=('{00000000-0000-0000-0000-000000000000}',1)), patch.object(native,'method',side_effect=dispatch):
            yield state

    def test_scan_is_read_only_and_releases_interfaces_both_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            for extended in (True,False):
                with self.handler(extended=extended) as state:
                    value=native.execute('downloaded_programs','scan',None,Path(tmp)/'cancel',5)
                    self.assertEqual(value['size'],80)
                    self.assertEqual(state.flags,[0])
                    self.assertEqual(state.purged,[])
                    self.assertEqual(len(state.released),2 if extended else 1)

    def test_changed_snapshot_never_purges_and_freed_bytes_are_not_estimates(self):
        with tempfile.TemporaryDirectory() as tmp,self.handler() as state:
            cancel=Path(tmp)/'cancel'
            expected=native.execute('downloaded_programs','scan',None,cancel,5)
            state.size=90
            with self.assertRaises(ValueError):native.execute('downloaded_programs','clean',expected,cancel,5)
            self.assertEqual(state.purged,[])
            state.size=80
            value=native.execute('downloaded_programs','clean',expected,cancel,5)
            self.assertEqual(state.purged,[80])
            self.assertEqual(value['size'],40)
            self.assertEqual(state.flags,[0,0x80,0x80])

    def test_callback_cancel_timeout_query_and_handler_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'cancel';callback=native.Progress(path,5)
            self.assertEqual(callback.status(),0)
            path.touch();self.assertLess(callback.status(),0)
            path.unlink();callback.deadline=time.monotonic()-1;self.assertLess(callback.status(),0)
            with self.assertRaises(ValueError):native.execute('DownloadsFolder','clean',{},path,5)
            with patch.object(native.C.windll.shell32,'IsUserAnAdmin',return_value=False):
                with self.assertRaises(PermissionError):native.execute('old_drivers','scan',None,path,5)


    def test_native_cancel_keeps_confirmed_partial_bytes(self):
        with tempfile.TemporaryDirectory() as tmp,self.handler() as state:
            path=Path(tmp)/'cancel'
            expected=native.execute('downloaded_programs','scan',None,path,5)
            state.abort=True
            result=native.execute('downloaded_programs','clean',expected,path,5)
            self.assertTrue(result['cancelled'])
            self.assertEqual(result['size'],40)


class TransportTests(unittest.TestCase):
    def test_hidden_worker_command_and_result_validation(self):
        from modules.platform_services import volume_cleanup_worker as worker
        process=MagicMock(returncode=0)
        process.poll.return_value=0
        def launch(command,**kwargs):
            self.assertIn(worker.WORKER_ARG,command)
            self.assertTrue(command[0].lower().endswith('pythonw.exe'))
            self.assertNotEqual(kwargs['creationflags'],0)
            root=Path(command[-1])
            data=json.loads((root/'request.json').read_text(encoding='utf-8'))
            self.assertEqual((data['key'],data['operation']),('internet_temp','scan'))
            (root/'result.json').write_text(json.dumps(dict(ok=True,value=dict(count=0,size=80))),encoding='utf-8')
            return process
        with patch.object(worker.subprocess,'Popen',side_effect=launch):
            value=worker.run_volume_cleanup('internet_temp','scan',None,Event(),time.monotonic()+10)
            self.assertEqual(value['size'],80)
        process.terminate.assert_not_called()

    def test_unresponsive_worker_has_bounded_timeout_and_cleanup(self):
        from modules.platform_services import volume_cleanup_worker as worker
        process=MagicMock(returncode=None)
        process.poll.return_value=None
        with patch.object(worker.subprocess,'Popen',return_value=process), patch.object(worker.time,'monotonic',side_effect=[0,0,2,2,13]):
            with self.assertRaises(TimeoutError):
                worker.run_volume_cleanup('internet_temp','scan',None,Event(),1)
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=3)

    def test_missing_result_is_failure_not_zero_success(self):
        from modules.platform_services import volume_cleanup_worker as worker
        process=MagicMock(returncode=123)
        process.poll.return_value=123
        with patch.object(worker.subprocess,'Popen',return_value=process):
            with self.assertRaises(OSError):
                worker.run_volume_cleanup('internet_temp','scan',None,Event(),time.monotonic()+10)


if __name__=='__main__':unittest.main()
