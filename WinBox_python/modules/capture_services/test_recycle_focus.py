"""原生回收站与命名焦点回归；真实回收仅使用本测试新建的临时数据。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import ctypes
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event,Thread
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QWidget
from modules.platform_services import windows_recycle_bin as native
from modules.platform_services.local_file_operations import recycle_local_entry
from modules.main_pages.packet_capture.openwrt.router_files_page import ValueDialog


class NativeRecycleTests(unittest.TestCase):
    def test_real_background_recycle_of_own_file_and_folder(self):
        with TemporaryDirectory() as folder:
            source=Path(folder)/'winbox-own-fixture.txt';source.write_bytes(b'only test data')
            directory=Path(folder)/'winbox-own-fixture-folder';directory.mkdir();(directory/'own.txt').write_bytes(b'only test data')
            errors=[]
            def run():
                try:
                    for path in (source,directory):
                        info=path.lstat();expected=(info.st_mode,info.st_size,info.st_mtime,info.st_uid,info.st_gid)
                        recycle_local_entry(str(path),folder,expected,Event())
                except BaseException as exc:errors.append(exc)
            worker=Thread(target=run,daemon=True);worker.start();worker.join(15)
            self.assertFalse(worker.is_alive(),'Native recycle did not finish')
            self.assertEqual(errors,[])
            self.assertFalse(source.exists());self.assertFalse(directory.exists())

    def test_error_and_aborted_result_release_resources(self):
        for fail_stage,aborted in ((21,False),(None,True)):
            ole=NS(CoInitializeEx=Mock(return_value=0),CoUninitialize=Mock(),CoCreateInstance=Mock())
            shell=NS(SHCreateItemFromParsingName=Mock())
            def create(*args):
                ctypes.cast(args[-1],ctypes.POINTER(ctypes.c_void_p))[0]=1
                return 0
            ole.CoCreateInstance.side_effect=create;shell.SHCreateItemFromParsingName.side_effect=create
            calls=[]
            def method(pointer,index,*types):
                def call(*args):
                    calls.append(index)
                    if index==22:ctypes.cast(args[-1],ctypes.POINTER(ctypes.c_long))[0]=int(aborted)
                    if index==5:
                        self.assertTrue(args[1]&0x00080000)
                        self.assertTrue(args[1]&0x00100000)
                    return -2147467259 if index==fail_stage else 0
                return call
            with patch.object(native,'_api',return_value=(ole,shell)),patch.object(native,'_method',side_effect=method):
                with self.assertRaises(OSError):native.move_to_recycle_bin('fixture',Event())
            self.assertEqual(calls.count(2),2);ole.CoUninitialize.assert_called_once()

    def test_cancel_does_not_start_com(self):
        event=Event();event.set()
        with patch.object(native,'_api') as load:
            with self.assertRaises(InterruptedError):native.move_to_recycle_bin('fixture',event)
            load.assert_not_called()


class NamingFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def test_default_name_selected_and_typing_replaces_it(self):
        parent=QWidget();parent.show()
        dialog=ValueDialog('新建文件夹','新建文件夹',parent)
        try:
            dialog.show();dialog.activateWindow();self.app.processEvents()
            self.assertIs(dialog.focusWidget(),dialog.edit)
            self.assertEqual(dialog.edit.selectedText(),'新建文件夹')
            QTest.keyClicks(dialog.edit,'folder-name')
            self.assertEqual(dialog.edit.text(),'folder-name')
        finally:dialog.close();parent.deleteLater();self.app.processEvents()
