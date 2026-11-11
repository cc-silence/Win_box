"""清理回归：身份数值越界与仅扫描勾选项，只使用隔离夹具。"""
from contextlib import closing
import dataclasses
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from modules.cleanup_services.catalog import SPECS, FileRule
from modules.cleanup_services.engine import CleanupEngine
from modules.cleanup_services.controller import CleanupController
from modules.platform_services.cleanup_file_ops import delete_unchanged

APP = QApplication.instance() or QApplication([])


class ScanIdentityTests(unittest.TestCase):
    """检查大编号和时间无损存储，删除前仍严格核对原值。"""
    def test_large_identity_is_stored_and_restored_without_precision_loss(self):
        spec = dataclasses.replace(SPECS[0], age_days=0)
        for inode in (2**63-1, 2**63, 2**64-1, 2**127+9):
            with self.subTest(inode=inode), tempfile.TemporaryDirectory(prefix="winbox-identity-") as directory:
                root = Path(directory)
                file = root/"cache.tmp"
                file.write_bytes(b"fixture")
                modified = ((2**63+12345)//100)*100
                info = SimpleNamespace(st_dev=123, st_ino=inode, st_size=7,
                                       st_mtime_ns=modified, st_ctime_ns=modified)
                engine = CleanupEngine({spec.key:(FileRule(str(root),("*.tmp",),False),)}, {},
                                       selected_keys=[spec.key])
                try:
                    with patch("modules.cleanup_services.engine.SPECS",(spec,)), \
                         patch("modules.cleanup_services.engine.walk_files",return_value=[(str(file),info)]):
                        stats=engine.scan(Event(),lambda _:None)
                        self.assertEqual(stats[spec.key]["count"],1)
                        with closing(sqlite3.connect(engine.db_path)) as db:
                            row=db.execute("SELECT inode,modified,typeof(inode),typeof(modified) FROM files").fetchone()
                        self.assertEqual(row,(str(inode),str(modified),"text","text"))
                        with patch("modules.cleanup_services.engine.delete_unchanged",return_value=7) as delete:
                            result=engine.clean([spec.key],Event(),lambda _:None)
                        self.assertEqual(delete.call_args.args[2],(123,inode,7,modified))
                        self.assertEqual(result["count"],1)
                        self.assertTrue(file.exists())
                finally:engine.close()

    def test_native_delete_still_checks_unsigned_file_id_and_modification_time(self):
        with tempfile.TemporaryDirectory(prefix="winbox-native-identity-") as directory:
            root=Path(directory);file=root/"cache.tmp";file.write_bytes(b"fixture")
            inode=2**64-2;modified=((2**63+12345)//100)*100
            ticks=modified//100+116444736000000000
            api=MagicMock()
            api.CreateFileW.return_value=777
            def information(handle,pointer):
                info=pointer._obj
                info.attributes=0;info.links=1;info.volume=123
                info.index_high=inode>>32;info.index_low=inode&0xffffffff
                info.size_high=0;info.size_low=7
                info.modified.dwHighDateTime=ticks>>32
                info.modified.dwLowDateTime=ticks&0xffffffff
                return 1
            def final_path(handle,buffer,length,flags):
                buffer.value=str(file);return len(str(file))
            api.GetFileInformationByHandle.side_effect=information
            api.GetFinalPathNameByHandleW.side_effect=final_path
            api.SetFileInformationByHandle.return_value=1
            with patch("modules.platform_services.cleanup_file_ops._kernel32",return_value=api):
                self.assertEqual(delete_unchanged(file,root,(123,inode,7,modified),()),7)
                api.SetFileInformationByHandle.assert_called_once()
                api.SetFileInformationByHandle.reset_mock()
                with self.assertRaises(ValueError):
                    delete_unchanged(file,root,(123,inode-1,7,modified),())
                api.SetFileInformationByHandle.assert_not_called()
            self.assertEqual(api.CloseHandle.call_count,2)
            self.assertTrue(file.exists())


class ScanSelectionTests(unittest.TestCase):
    """检查未勾选项不探测、不扫描且不能使用旧清单清理。"""
    def test_unchecked_files_system_and_policies_are_never_probed(self):
        specs=tuple(dataclasses.replace(s,age_days=0) for s in SPECS if s.key in ("user_temp","pip","recycle","uv","system_updates","winbox_packages"))
        with tempfile.TemporaryDirectory(prefix="winbox-scan-scope-") as directory:
            root=Path(directory);(root/"selected.tmp").write_bytes(b"selected")
            rules={s.key:(FileRule("%UNSELECTED_VARIABLE%",("*",),True),) for s in specs}
            rules["user_temp"]=(FileRule(str(root),("*.tmp",),False),)
            adapter=MagicMock();policy=MagicMock();process=MagicMock(return_value=False)
            engine=CleanupEngine(rules,{},system=adapter,process_check=process,
                                 file_policies={"winbox_packages":policy},selected_keys=["user_temp"])
            reports=[]
            try:
                with patch("modules.cleanup_services.engine.SPECS",specs):
                    stats=engine.scan(Event(),reports.append)
                    self.assertEqual(stats["user_temp"]["count"],1)
                    self.assertEqual({r["item"]["key"] for r in reports},{"user_temp"})
                    self.assertTrue(all(r["total"]==1 for r in reports))
                    for spec in specs:
                        if spec.key!="user_temp":
                            self.assertTrue(stats[spec.key]["pending"])
                    adapter.scan.assert_not_called();process.assert_not_called()
                    policy.prepare.assert_not_called();policy.protected.assert_not_called()
                    with self.assertRaises(ValueError):
                        engine.clean(["recycle"],Event(),lambda _:None)
                    adapter.clean.assert_not_called()
                    engine.selected_keys=frozenset()
                    engine.system_snapshots["recycle"]={"count":99}
                    empty=engine.scan(Event(),lambda _:self.fail("Empty scope reported scanning"))
                    self.assertFalse(engine.system_snapshots)
                    self.assertTrue(all(s["pending"] for s in empty.values()))
                    with closing(sqlite3.connect(engine.db_path)) as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM files").fetchone()[0],0)
            finally:engine.close()

    def test_controller_does_not_load_unchecked_custom_or_firefox_paths(self):
        manager=MagicMock()
        controller=CleanupController(custom_paths_manager=manager)
        controller._scan_keys=frozenset(["user_temp"])
        try:
            with patch("modules.platform_services.cleanup_browser_paths.portable_firefox_cache_paths") as firefox, \
                 patch("modules.cleanup_services.downloaded_packages.DownloadedPackagePolicy"):
                engine=controller._make_engine()
            try:
                self.assertEqual(engine.selected_keys,frozenset(["user_temp"]))
                self.assertEqual(engine.custom_roots,())
                manager.load.assert_not_called()
                manager.active_paths.assert_not_called()
                firefox.assert_not_called()
            finally:engine.close()
        finally:controller.dispose()

    def test_page_only_scans_checked_and_new_selection_requires_rescan(self):
        from modules.main_pages.system_cleanup_page import SystemCleanupPage
        specs=tuple(dataclasses.replace(s,age_days=0) for s in SPECS if s.key in ("user_temp","pip"))
        with tempfile.TemporaryDirectory(prefix="winbox-page-scope-") as directory:
            root=Path(directory);(root/"cache.tmp").write_bytes(b"fixture")
            controller=CleanupController()
            controller._factory=lambda:CleanupEngine(
                {s.key:(FileRule(str(root),("*.tmp",),False),) for s in specs},{},
                selected_keys=controller._scan_keys)
            page=SystemCleanupPage(controller=controller)
            try:
                page.select_all(False)
                with patch.object(controller,"preflight") as preflight:
                    page.start_scan()
                    preflight.assert_not_called()
                page.table.items["user_temp"].setCheckState(0,Qt.Checked)
                reports=[]
                controller.progress.connect(reports.append)
                with patch("modules.cleanup_services.engine.SPECS",specs), \
                     patch("modules.platform_services.process_service.list_processes_by_names",return_value=[]):
                    page.start_scan()
                    deadline=time.monotonic()+4
                    while controller.active and time.monotonic()<deadline:
                        APP.processEvents();time.sleep(.01)
                    APP.processEvents()
                    self.assertFalse(controller.active)
                    self.assertTrue(page.scanned)
                    self.assertEqual({r["item"]["key"] for r in reports},{"user_temp"})
                    self.assertTrue(page.stats["pip"]["pending"])
                    self.assertIn("\u672a\u626b\u63cf",page.table.items["pip"].text(3))
                    page.table.items["pip"].setCheckState(0,Qt.Checked)
                    self.assertIn("\u8bf7\u70b9\u51fb\u5f00\u59cb\u626b\u63cf",page.status.text())
                    self.assertEqual(page.selected_keys(),["user_temp"])
            finally:controller.dispose();page.close();page.deleteLater()


if __name__=="__main__":unittest.main()
