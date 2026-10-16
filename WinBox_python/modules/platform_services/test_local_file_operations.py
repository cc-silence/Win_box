"""本机删除保护回归；只操作临时夹具，系统回收站调用均为模拟。"""
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from .local_file_operations import recycle_local_entry


class LocalRecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        self.file=self.folder/'fixture.txt'
        self.file.write_bytes(b'fixture')
        info=self.file.lstat()
        self.expected=(info.st_mode,info.st_size,info.st_mtime,info.st_uid,info.st_gid)
        self.cancel=Event()

    def invoke(self,**changes):
        args=dict(path=str(self.file),parent=str(self.folder),expected=self.expected,cancel=self.cancel)
        args.update(changes)
        return recycle_local_entry(**args)

    def test_confirmed_file_uses_trash(self):
        with patch('modules.platform_services.local_file_operations.move_to_recycle_bin') as move:
            move.return_value=True
            self.assertEqual(self.invoke(),str(self.file))
            move.assert_called_once_with(str(self.file),self.cancel)
        self.assertEqual(self.file.read_bytes(),b'fixture')

    def test_failure_never_removes_source(self):
        with patch('modules.platform_services.local_file_operations.move_to_recycle_bin') as move:
            move.return_value=False
            with self.assertRaises(OSError):self.invoke()
        self.assertEqual(self.file.read_bytes(),b'fixture')

    def test_cancel_stale_parent_root_relative(self):
        with patch('modules.platform_services.local_file_operations.move_to_recycle_bin') as move:
            for changes in (dict(expected=(0,)*5),dict(parent=str(self.folder.parent)),
                            dict(path=self.file.name),dict(path=self.folder.anchor)):
                with self.subTest(changes=changes),self.assertRaises(ValueError):self.invoke(**changes)
            self.cancel.set()
            with self.assertRaises(InterruptedError):self.invoke()
            move.assert_not_called()

    def test_folder_supported(self):
        folder=self.folder/'directory'
        folder.mkdir()
        info=folder.lstat()
        expected=(info.st_mode,info.st_size,info.st_mtime,info.st_uid,info.st_gid)
        with patch('modules.platform_services.local_file_operations.move_to_recycle_bin') as move:
            move.return_value=True
            self.invoke(path=str(folder),expected=expected)
            move.assert_called_once_with(str(folder),self.cancel)
