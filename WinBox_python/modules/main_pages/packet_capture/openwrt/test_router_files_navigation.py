"""文件浏览导航与快捷键的离屏回归，不执行真实远程操作。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import stat
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from PySide6.QtCore import QObject,Signal,Qt
from PySide6.QtWidgets import QApplication,QWidget
from PySide6.QtTest import QTest
from modules.main_pages.packet_capture.openwrt.router_files_page import RouterFilesPage,readable_size
from modules.display_privacy import DisplayPrivacy


class FileNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        class Service(QObject):
            completed=Signal(str,object)
            failed=Signal(str,str)
            progress=Signal(str,object)
            def __init__(self):
                super().__init__()
                self.manager=NS(ssh=NS(connected=True,_client=object()))
                self.calls=[]
                self.cancel=Mock()
            def submit(self,action,**args):
                key=str(len(self.calls))
                self.calls.append((key,action,args))
                return key
        notice=patch("modules.main_pages.packet_capture.openwrt.router_files_page.MessageDialog.exec",return_value=1)
        notice.start();self.addCleanup(notice.stop)
        self.service=Service()
        self.parent=QWidget()
        self.parent.display_privacy=DisplayPrivacy(self.parent)
        self.parent.display_privacy.register_values(('fixture-ssid',))
        self.page=RouterFilesPage(self.service,parent=self.parent)
        self.page.resize(1250,700)
        self.parent.resize(1250,700)
        self.parent.show()
        self.parent.activateWindow()
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page.dispose()
        self.parent.deleteLater()
        self.app.processEvents()

    def result(self,path,entries=()):
        self.service.completed.emit(self.service.calls[-1][0],dict(path=path,entries=list(entries)))

    @staticmethod
    def entry(name,size=1,directory=False):
        return dict(name=name,path='/'+name,size=size,mode=(stat.S_IFDIR if directory else stat.S_IFREG)|0o755,modified=100,identity=(0,size,100,0,0))

    def test_terminal_toolbar_uses_current_directory_not_selection_or_draft(self):
        self.page._navigate(True,'/root')
        self.result('/root',[self.entry('selected-folder',directory=True)])
        self.page.remote_tree.setCurrentItem(self.page.remote_tree.topLevelItem(0))
        self.page.remote_path.setText('/not-yet-entered')
        requests=[];self.page.terminalRequested.connect(lambda path,script:requests.append((path,script)))
        self.assertEqual(self.page.terminal_button.text(),'在终端中打开当前目录')
        self.page.terminal_button.click()
        self.assertEqual(requests,[('/root',False)])
        self.page._navigate(True,'/root/.winbox-tools');self.result('/root/.winbox-tools')
        self.page._toggle_view(True);self.page.terminal_button.click()
        self.assertEqual(requests[-1],('/root/.winbox-tools',False))
        self.service.manager.ssh.connected=False;self.page._apply_connection(None)
        self.assertFalse(self.page.terminal_button.isEnabled())
        self.page._open_current_directory_in_terminal()
        self.assertEqual(len(requests),2)

    def test_terminal_toolbar_runs_one_file_and_tracks_both_views(self):
        entries=[self.entry('run.sh'),self.entry('binary'),self.entry('folder',directory=True),dict(self.entry('notes.txt'),mode=stat.S_IFREG|0o644)]
        self.page._navigate(True,'/root');self.result('/root',entries)
        requests=[];self.page.terminalRequested.connect(lambda path,run:requests.append((path,run)))
        tree=self.page.remote_tree
        def select(name):
            tree.clearSelection()
            item=next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount()) if tree.topLevelItem(i).data(0,Qt.UserRole)['name']==name)
            tree.setCurrentItem(item);item.setSelected(True)
        for name in ('run.sh','binary'):
            select(name)
            self.assertEqual(self.page.terminal_button.text(),'在终端中运行当前文件')
            self.page.terminal_button.click();self.assertEqual(requests[-1],('/'+name,True))
        self.page._toggle_view(True);select('run.sh');self.page.terminal_button.click()
        self.assertEqual(requests[-1],('/run.sh',True))
        for name in ('folder','notes.txt'):
            select(name);self.page.terminal_button.click();self.assertEqual(requests[-1],('/root',False))
        select('binary')
        second=next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount()) if tree.topLevelItem(i).data(0,Qt.UserRole)['name']=='run.sh')
        second.setSelected(True);self.page.terminal_button.click();self.assertEqual(requests[-1],('/root',False))
        tree.clearSelection();self.assertEqual(self.page.terminal_button.text(),'在终端中打开当前目录')

    def test_folders_submit_directory_copy_and_received_selection(self):
        self.page._navigate(True,'/root')
        self.result('/root',[self.entry('source-folder',directory=True)])
        self.page.remote_tree.setCurrentItem(self.page.remote_tree.topLevelItem(0))
        self.assertTrue(self.page._transfer_buttons[True].isEnabled())
        self.page._confirm=Mock(return_value=True)
        self.page._transfer(True)
        key,action,args=self.service.calls[-1]
        self.assertEqual(action,'file_batch')
        self.assertEqual(args['jobs'][0]['operation'],'download_directory')
        self.assertTrue(self.page._transfers[key].isVisible())
        self.assertEqual(self.page._transfers[key].bar.maximum(),0)
        self.assertEqual(args['jobs'][0]['arguments']['remote'],'/source-folder')
        self.page._transfers[key].request_cancel()
        self.service.failed.emit(key,'cancelled')

    def test_navigation_disconnect_is_visible_and_notice_deduplicated(self):
        self.page._navigate(True,'/root');self.result('/root')
        calls=len(self.service.calls);self.service.manager.ssh.connected=False
        with patch('modules.main_pages.packet_capture.openwrt.router_files_page.MessageDialog.exec',return_value=1) as notice:
            self.page._up(True);self.page._refresh(True);self.page._history_step(True,-1)
            notice.assert_called_once()
        self.assertEqual(len(self.service.calls),calls)
        self.assertTrue(self.page.connection_notice.isVisible())
        self.assertIn('重新登录',self.page.connection_notice.text())
        self.service.manager.ssh.connected=True;self.page._apply_connection(None)
        self.assertFalse(self.page.connection_notice.isVisible())

    def test_history_only_commits_success_and_branches(self):
        self.page._navigate(True,'/')
        self.result('/')
        self.page._navigate(True,'/a')
        self.result('/a')
        self.page._history_step(True,-1)
        self.result('/')
        self.page._navigate(True,'/b')
        self.result('/b')
        self.assertEqual(self.page._history[True],['/','/b'])
        self.page._navigate(True,'/missing')
        self.service.failed.emit(self.service.calls[-1][0],'missing')
        self.assertEqual(self.page.remote_path.text(),'/b')
        self.assertEqual(self.page._history[True],['/','/b'])

    def test_late_result_cannot_replace_latest_directory(self):
        self.page._navigate(True,'/old')
        old=self.service.calls[-1][0]
        self.page._navigate(True,'/new')
        self.service.cancel.assert_called_with(old)
        self.service.completed.emit(old,dict(path='/old',entries=[self.entry('old')]))
        self.result('/new',[self.entry('new')])
        self.assertEqual(self.page.remote_path.text(),'/new')
        self.assertEqual(self.page.remote_tree.topLevelItem(0).text(0),'new')
        self.assertFalse(self.page.pending)
        self.assertFalse(hasattr(self.page,"cancel_button"))

    def test_directory_first_both_orders_numeric_sizes_and_privacy(self):
        self.page._navigate(True,'/')
        self.result('/',[self.entry('fixture-ssid',11),self.entry('aa',2),self.entry('folder',999,True)])
        tree=self.page.remote_tree
        for order in (Qt.AscendingOrder,Qt.DescendingOrder):
            tree.sortItems(1,order)
            self.assertEqual(tree.topLevelItem(0).text(2),'文件夹')
        tree.sortItems(0,Qt.AscendingOrder)
        before=[tree.topLevelItem(i).data(0,Qt.UserRole)['path'] for i in range(3)]
        self.parent.display_privacy.set_enabled(True)
        self.assertEqual(before,[tree.topLevelItem(i).data(0,Qt.UserRole)['path'] for i in range(3)])
        tree.setCurrentItem(tree.topLevelItem(2))
        self.page._copy_path(True)
        self.assertNotIn('fixture-ssid',self.app.clipboard().text())
        self.assertEqual(readable_size(1073741824),'1.0 GB')

    def test_filter_does_not_leave_hidden_action_target(self):
        self.page._navigate(True,'/')
        self.result('/',[self.entry('one'),self.entry('two')])
        tree=self.page.remote_tree
        tree.setCurrentItem(tree.topLevelItem(0))
        self.page._search[True].setText('two')
        self.assertIsNone(self.page._selected(True))
        self.assertFalse(self.page._transfer_buttons[True].isEnabled())
        self.assertIn('1',self.page._footers[True].text())

    def test_shortcuts_and_refresh_keep_selection(self):
        self.page._navigate(True,'/')
        self.result('/',[self.entry('one')])
        tree=self.page.remote_tree
        tree.setCurrentItem(tree.topLevelItem(0))
        tree.setFocus()
        self.app.processEvents()
        self.page._mutate=Mock()
        QTest.keyClick(tree,Qt.Key_F2)
        self.page._mutate.assert_called_with('rename')
        QTest.keyClick(tree,Qt.Key_F5)
        self.result('/',[self.entry('one')])
        self.assertEqual(self.page._selected()['name'],'one')

    def test_disconnect_invalidates_history_and_remote_entries(self):
        self.page._navigate(True,'/old')
        self.result('/old',[self.entry('old')])
        self.service.manager.ssh.connected=False
        self.page._apply_connection(None)
        self.assertFalse(self.page._history[True])
        self.assertEqual(self.page.remote_tree.topLevelItemCount(),0)
        self.assertFalse(self.page._transfer_buttons[True].isEnabled())


    def test_default_directory_and_shared_icon_selection(self):
        self.assertEqual(self.page.remote_path.text(),'/root')
        self.page._navigate(True,'/root')
        self.result('/root',[self.entry('one'),self.entry('folder',1,True)])
        stack,tree,icons=self.page._views[True]
        self.assertIs(icons.model(),tree.model())
        self.assertIs(icons.selectionModel(),tree.selectionModel())
        calls=len(self.service.calls)
        self.page._toggle_view(True)
        icons.setCurrentIndex(tree.model().index(1,0))
        self.assertEqual(self.page._selected()['name'],'one')
        self.assertEqual(len(tree.selectionModel().selectedIndexes()),5)
        self.assertFalse(tree.itemDelegate()._show_focus_rect)
        self.assertFalse(icons.itemDelegate()._show_focus_rect)
        self.assertEqual(len(self.service.calls),calls)
        self.page._toggle_view(True)
        self.assertEqual(self.page._selected()['name'],'one')
        self.page._search[True].setText('folder')
        self.assertTrue(icons.isRowHidden(1))
        self.assertIsNone(self.page._selected())

    def test_drag_copy_reuses_upload_and_confirmation(self):
        from PySide6.QtCore import QMimeData
        from modules.main_pages.packet_capture.openwrt.router_file_widgets import FileDragMixin
        source=self.page.local_tree
        target=self.page.remote_tree
        entry=self.entry('data.log',12)
        self.page._drag_file=('token',entry,source)
        mime=QMimeData()
        mime.setData(FileDragMixin.MIME,b'token')
        event=Mock()
        event.source.return_value=source
        event.mimeData.return_value=mime
        self.assertTrue(target.can_drop(event))
        self.page._confirm=Mock(return_value=True)
        target.dropEvent(event)
        self.assertEqual(self.service.calls[-1][1],'upload')
        self.assertEqual(self.service.calls[-1][2]['remote'],'/root/data.log')
        event.setDropAction.assert_called_with(Qt.CopyAction)
        event.source.return_value=Mock()
        self.assertFalse(target.can_drop(event))
        event.source.return_value=source
        self.page.service.manager.ssh.connected=False
        self.assertFalse(target.can_drop(event))

    def test_drop_overwrite_cancel_does_not_submit(self):
        self.page._navigate(True,'/root')
        self.result('/root',[self.entry('data.log',12)])
        # Existing entry path must match the directory used by the upload.
        item=self.page.remote_tree.topLevelItem(0)
        data=item.data(0,Qt.UserRole)
        data['path']='/root/data.log'
        item.setData(0,Qt.UserRole,data)
        self.page._confirm=Mock(return_value=False)
        calls=len(self.service.calls)
        self.page._transfer(False,self.entry('data.log',12))
        self.assertEqual(len(self.service.calls),calls)
        self.page._confirm.assert_called_once()

    def test_large_progress_cancel_waits_for_completion(self):
        self.page._transfer(False,self.entry('large.log',16*1048576))
        key=self.service.calls[-1][0]
        dialog=self.page._transfers[key]
        self.assertTrue(dialog.isVisible())
        self.service.progress.emit(key,dict(completed=8*1048576,total=16*1048576))
        self.assertEqual(dialog.bar.value(),500)
        dialog.reject()
        self.service.cancel.assert_called_with(key)
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.cancel_button.isEnabled())
        self.service.failed.emit(key,'cancelled')
        self.assertFalse(dialog.isVisible())
        self.assertFalse(self.page._transfers)

    def test_small_transfer_does_not_flash_dialog(self):
        self.page._transfer(False,self.entry('small.log',12))
        key=self.service.calls[-1][0]
        dialog=self.page._transfers[key]
        self.assertFalse(dialog.isVisible())
        self.service.progress.emit(key,dict(completed=12,total=12))
        self.assertEqual(dialog.bar.value(),1000)
        self.assertFalse(dialog.isVisible())
        self.service.completed.emit(key,'/root/small.log')
        self.assertFalse(self.page._transfers)


    def test_failed_large_transfer_reports_and_releases_dialog(self):
        self.page._transfer(False,self.entry('large.log',16*1048576))
        key=self.service.calls[-1][0]
        dialog=self.page._transfers[key]
        self.service.failed.emit(key,'write failed')
        self.assertFalse(dialog.running)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.message.text(),'write failed')
        dialog.reject()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(self.page._transfers)

    def test_slow_small_transfer_shows_progress_without_timer(self):
        self.page._transfer(False,self.entry('small.log',1000))
        key=self.service.calls[-1][0]
        dialog=self.page._transfers[key]
        dialog.started-=2
        self.service.progress.emit(key,dict(completed=500,total=1000))
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.bar.value(),500)
        self.service.completed.emit(key,'/root/small.log')
        self.assertFalse(dialog.isVisible())


    def test_desktop_default_uses_public_redirected_desktop(self):
        from pathlib import Path
        from unittest.mock import patch
        with patch('modules.main_pages.packet_capture.openwrt.router_files_page.current_user_desktop',return_value=Path('C:/redirected-desktop')):
            page=RouterFilesPage(self.service,parent=self.parent)
        self.assertEqual(page.local_path.text(),str(Path('C:/redirected-desktop')))
        page.dispose()
        page.deleteLater()

    def test_local_hidden_toggle_updates_both_views_without_read(self):
        entries=[self.entry('normal'),self.entry('attribute-hidden'),self.entry('.dot-file')]
        entries[1]['hidden']=True
        self.page._navigate(False,self.page._current_path[False])
        self.result(self.page._current_path[False],entries)
        stack,tree,icons=self.page._views[False]
        hidden=[item.text(0) for item in [tree.topLevelItem(i) for i in range(3)] if item.isHidden()]
        self.assertEqual(set(hidden),{'attribute-hidden','.dot-file'})
        calls=len(self.service.calls)
        self.page.hidden_button.click()
        self.assertTrue(self.page._show_hidden)
        self.assertTrue(all(not tree.topLevelItem(i).isHidden() and not icons.isRowHidden(i) for i in range(3)))
        self.assertEqual(len(self.service.calls),calls)
        self.page.hidden_button.click()
        self.assertFalse(self.page._show_hidden)

    def test_upload_receiving_file_selected_in_icon_view(self):
        self.page._toggle_view(True)
        self.page._transfer(False,self.entry('received.log',12))
        transfer=self.service.calls[-1][0]
        self.service.completed.emit(transfer,'/root/received.log')
        key=next(key for key,action,args in self.service.calls if action=='list' and args['path']=='/root')
        entry=self.entry('received.log',12);entry['path']='/root/received.log'
        self.service.completed.emit(key,dict(path='/root',entries=[entry]))
        self.app.processEvents()
        self.assertEqual(self.page._selected(True)['path'],'/root/received.log')
        self.assertTrue(self.page._views[True][2].hasFocus())

    def test_download_hidden_file_is_revealed_and_focused(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            self.page._current_path[False]=temp
            self.page.local_path.setText(temp)
            self.page._transfer(True,self.entry('.received.log',12))
            transfer=self.service.calls[-1][0]
            target=str(Path(temp)/'.received.log')
            self.service.completed.emit(transfer,target)
            key=next(key for key,action,args in self.service.calls if action=='local_list' and args['path']==temp)
            entry=self.entry('.received.log',12);entry['path']=target;entry['hidden']=True
            self.service.completed.emit(key,dict(path=temp,entries=[entry]))
            self.app.processEvents()
            self.assertEqual(self.page._selected(False)['path'],target)
            self.assertFalse(self.page._show_hidden)
            self.assertTrue(self.page.local_tree.hasFocus())
            self.assertFalse(self.page.local_tree.topLevelItem(0).isHidden())
            self.page._navigate(False,temp)
            self.result(temp,[entry])
            self.assertTrue(self.page.local_tree.topLevelItem(0).isHidden())

    def test_local_metadata_hidden_flags(self):
        from modules.platform_services.file_metadata import local_entry_hidden
        self.assertTrue(local_entry_hidden('hidden',NS(st_file_attributes=2)))
        self.assertTrue(local_entry_hidden('system',NS(st_file_attributes=4)))
        self.assertTrue(local_entry_hidden('.config',NS(st_file_attributes=0)))
        self.assertFalse(local_entry_hidden('file',NS(st_file_attributes=0)))


    def test_connection_change_does_not_focus_new_device(self):
        self.page._transfer(False,self.entry('received.log',12))
        key=self.service.calls[-1][0]
        self.service.manager.ssh._client=object()
        calls=len(self.service.calls)
        self.service.completed.emit(key,'/root/received.log')
        self.assertEqual(len(self.service.calls),calls)
        self.assertFalse(self.page._transfer_destinations)

    def test_local_delete_confirm_cancel_and_refresh(self):
        from unittest.mock import patch
        from modules.main_pages.packet_capture.openwrt import router_files_page as module
        self.page._navigate(False,'/fixture')
        entry=self.entry('local.txt');entry['path']='/fixture/local.txt'
        self.result('/fixture',[entry])
        self.page.local_tree.setCurrentItem(self.page.local_tree.topLevelItem(0))
        count=len(self.service.calls)
        with patch.object(module.ConfirmDialog,'exec',return_value=module.ConfirmDialog.Rejected):
            self.page._delete_local()
        self.assertEqual(len(self.service.calls),count)
        with patch.object(module.ConfirmDialog,'exec',return_value=module.ConfirmDialog.Accepted):
            self.page._delete_local()
        key,action,args=self.service.calls[-1]
        self.assertEqual(action,'local_delete')
        self.assertEqual(args['parent'],'/fixture')
        self.assertEqual(args['expected'],entry['identity'])
        self.service.completed.emit(key,entry['path'])
        self.assertEqual(self.service.calls[-1][1],'local_list')

    def test_shared_progress_cancel_and_failure(self):
        from modules.common_widgets.task_progress_dialog import TaskProgressDialog
        dialog=TaskProgressDialog('Fixture',parent=self.page,show_immediately=False)
        cancelled=Mock()
        dialog.cancelRequested.connect(cancelled)
        dialog.update_progress(dict(completed=25,total=100))
        self.assertEqual(dialog.bar.value(),250)
        self.assertEqual(dialog.message.text(),'25%')
        dialog.reject();dialog.request_cancel()
        cancelled.assert_called_once()
        self.assertTrue(dialog.running)
        self.assertFalse(dialog.cancel_button.isEnabled())
        dialog.finish(False,'cancelled')
        self.assertFalse(dialog.running)
        failed=TaskProgressDialog('Fixture',parent=self.page,show_immediately=False)
        failed.finish(False,'fixture failure')
        self.assertTrue(failed.isVisible())
        self.assertEqual(failed.message.text(),'fixture failure')
        failed.reject()

    def test_shared_progress_two_themes_four_scales(self):
        from modules.common_widgets.task_progress_dialog import TaskProgressDialog
        from modules.ui_scale_manager import UiScaleManager
        from modules.config_manager import BASE_DIR
        for light in (True,False):
            for scale in UiScaleManager.GLOBAL_LEVELS:
                with self.subTest(light=light,scale=scale):
                    manager=UiScaleManager(scale)
                    parent=QWidget()
                    parent.scale_manager=manager
                    dialog=TaskProgressDialog('Fixture',parent=parent)
                    qss=(BASE_DIR/'themes'/('light_page_base.qss' if light else 'dark_page_base.qss')).read_text(encoding='utf-8')
                    dialog.setStyleSheet(manager.scale_stylesheet(qss))
                    dialog.update_progress(dict(completed=50,total=100))
                    self.app.processEvents()
                    self.assertEqual(dialog.bar.height(),(6*scale+50)//100)
                    self.assertFalse(dialog.bar.isTextVisible())
                    self.assertFalse(dialog.grab().isNull())
                    dialog.finish(True)
                    parent.deleteLater()
