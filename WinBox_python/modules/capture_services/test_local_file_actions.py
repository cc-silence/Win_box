"""本地文件操作定向回归；仅创建临时文件，回收站删除使用模拟。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock,patch
import unittest

from PySide6.QtCore import QFile,Qt
from PySide6.QtWidgets import QApplication
from modules.platform_services.local_file_operations import create_local_directory,recycle_local_entry
from modules.capture_services.router_file_batch import run_file_batch
from modules.capture_services import test_router_management as management
from modules.main_pages.packet_capture.openwrt import test_router_files_navigation as navigation
from modules.main_pages.packet_capture.openwrt import router_files_page as page_module


class LocalOperationTests(unittest.TestCase):
    def test_installed_qt_instance_contract_on_nonexistent_path(self):
        with TemporaryDirectory() as folder:
            result=QFile(str(Path(folder)/'does-not-exist')).moveToTrash()
            self.assertIs(result,False)

    def test_create_unicode_folder_and_refuse_overwrite(self):
        with TemporaryDirectory() as folder:
            target=create_local_directory(folder,'新建文件夹',Event())
            self.assertTrue(Path(target).is_dir())
            (Path(target)/'keep').write_bytes(b'keep')
            with self.assertRaises(FileExistsError):create_local_directory(folder,'新建文件夹',Event())
            self.assertEqual((Path(target)/'keep').read_bytes(),b'keep')

    def test_create_invalid_names_never_escape_parent(self):
        with TemporaryDirectory() as folder:
            for name in ('','..','../escape','a/b','a\\b','C:escape','CON','NUL.txt','folder.','folder ','a?b','a\x00b'):
                with self.subTest(name=name),self.assertRaises(ValueError):
                    create_local_directory(folder,name,Event())
            self.assertEqual(list(Path(folder).iterdir()),[])

    def test_create_cancel_invalid_parent_and_permission(self):
        with TemporaryDirectory() as folder:
            event=Event();event.set()
            with self.assertRaises(InterruptedError):create_local_directory(folder,'new',event)
            with self.assertRaises(ValueError):create_local_directory('relative','new',Event())
            with patch.object(Path,'mkdir',side_effect=PermissionError('fixture')):
                with self.assertRaises(PermissionError):create_local_directory(folder,'new',Event())
            self.assertFalse((Path(folder)/'new').exists())

    def test_batch_bool_contract_partial_failure_no_permanent_delete(self):
        with TemporaryDirectory() as folder:
            jobs=[]
            for name in ('one','two'):
                target=Path(folder)/name;target.write_bytes(b'fixture');info=target.lstat()
                identity=(info.st_mode,info.st_size,info.st_mtime,info.st_uid,info.st_gid)
                jobs.append(dict(operation='local_delete',arguments=dict(path=str(target),parent=folder,expected=identity),size=1,name=name))
            with patch('modules.platform_services.local_file_operations.move_to_recycle_bin') as move:
                move.side_effect=(True,False)
                result=run_file_batch(None,jobs,Event(),Mock(),lambda:True)
            self.assertEqual(len(result['results']),1)
            self.assertTrue(result['error'])
            self.assertNotIn('unpack',result['error'])
            self.assertEqual(len(list(Path(folder).iterdir())),2)


class LocalQueueTests(unittest.TestCase):
    setUp=management.QueueTests.setUp
    def tearDown(self):
        self.service.shutdown();self.owner.deleteLater();self.app.processEvents()

    def test_create_uses_background_job_and_returns_actual_path(self):
        with TemporaryDirectory() as folder:
            key=self.service.submit('local_mkdir',parent=folder,name='created')
            self.assertFalse((Path(folder)/'created').exists())
            operation,event,success,options=self.owner.jobs[key]
            result=operation(event,Mock())
            self.assertEqual(result,str(Path(folder)/'created'))
            self.assertTrue(Path(result).is_dir())

    def test_cancel_prevents_creation(self):
        with TemporaryDirectory() as folder:
            key=self.service.submit('local_mkdir',parent=folder,name='created')
            self.service.cancel(key)
            operation,event,success,options=self.owner.jobs[key]
            with self.assertRaises(InterruptedError):operation(event,Mock())
            self.assertEqual(list(Path(folder).iterdir()),[])


class LocalPageTests(unittest.TestCase):
    setUp=navigation.FileNavigationTests.setUp
    tearDown=navigation.FileNavigationTests.tearDown
    result=navigation.FileNavigationTests.result
    entry=staticmethod(navigation.FileNavigationTests.entry)
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_new_folder_cancel_does_not_submit(self):
        calls=len(self.service.calls)
        with patch.object(page_module.ValueDialog,'exec',return_value=page_module.ValueDialog.Rejected):
            self.page.local_mkdir_button.click()
        self.assertEqual(len(self.service.calls),calls)

    def test_current_directory_submit_and_created_folder_focus_both_views(self):
        with TemporaryDirectory() as folder:
            self.page._navigate(False,folder);self.result(folder)
            self.page.local_path.setText('not-entered-yet')
            with patch.object(page_module.ValueDialog,'exec',return_value=page_module.ValueDialog.Accepted):
                self.page.local_mkdir_button.click()
            key,action,args=self.service.calls[-1]
            self.assertEqual(action,'local_mkdir');self.assertEqual(args['parent'],folder)
            self.assertEqual(args['name'],'新建文件夹')
            target=str(Path(folder)/args['name'])
            self.service.completed.emit(key,target)
            browse_key,action,args=self.service.calls[-1]
            self.assertEqual(action,'local_list');self.assertEqual(args['path'],folder)
            entry=self.entry('新建文件夹',directory=True);entry['path']=target
            self.service.completed.emit(browse_key,dict(path=folder,entries=[entry]))
            self.assertEqual(self.page._selected_entries(False)[0]['path'],target)
            self.assertTrue(self.page.local_tree.hasFocus())
            self.page._toggle_view(False)
            self.assertEqual(self.page._selected_entries(False)[0]['path'],target)

    def test_disconnected_button_is_disabled(self):
        self.service.manager.ssh.connected=False;self.page._apply_connection(None)
        self.assertFalse(self.page.local_mkdir_button.isEnabled())

    def test_new_folder_button_matches_toolbar_two_themes_four_scales(self):
        from PySide6.QtWidgets import QWidget
        from modules.ui_scale_manager import UiScaleManager
        from modules.main_pages.base_page_styles import inject_font_points
        from modules.config_manager import BASE_DIR
        for light in (True,False):
            for scale in UiScaleManager.GLOBAL_LEVELS:
                parent=QWidget();parent.scale_manager=UiScaleManager(scale)
                parent.light_theme=light
                page=page_module.RouterFilesPage(self.service,parent=parent)
                try:
                    template=(BASE_DIR/'themes/page_partials'/('packet_capture_light.qss' if light else 'packet_capture_dark.qss')).read_text(encoding='utf-8')
                    factor=scale/100
                    page.setStyleSheet(inject_font_points(template,12*factor,10*factor,9*factor,parent.scale_manager))
                    page.set_light_theme(light);page.resize(round(1400*factor),round(700*factor))
                    parent.resize(page.size());parent.show();page.show();self.app.processEvents()
                    button=page.local_mkdir_button
                    self.assertEqual(button.text(),'新建文件夹')
                    self.assertFalse(button.icon().isNull())
                    self.assertGreaterEqual(button.width(),button.fontMetrics().horizontalAdvance(button.text()))
                    self.assertFalse(page.grab().isNull())
                finally:
                    page.dispose();parent.deleteLater();self.app.processEvents()
