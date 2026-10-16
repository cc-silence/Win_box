"""多字典、批量文件及圆角绘制的离线回归，不访问真实设备。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QAbstractItemView
from PySide6.QtTest import QTest
from modules.common_widgets.rounded_progress_bar import RoundedProgressBar
from modules.capture_services.openwrt.password_verification import OpenWrtPasswordVerifier, dictionary_paths
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.capture_services.router_file_batch import run_file_batch
from modules.main_pages.packet_capture.openwrt import test_router_files_navigation as navigation
from modules.capture_services import test_router_management as management


class DictionaryTests(unittest.TestCase):
    def test_order_dedup_missing_and_cancel(self):
        with tempfile.TemporaryDirectory() as folder:
            first,second=Path(folder)/"one.txt",Path(folder)/"two.txt"
            first.write_text("abcdefgh\nshort\nijklmnop\n",encoding="utf-8")
            second.write_text("ijklmnop\nqrstuvwx\n",encoding="utf-8")
            candidates,skipped=OpenWrtPasswordVerifier.load_candidates((first,second))
            self.assertEqual(candidates,("abcdefgh","ijklmnop","qrstuvwx"))
            self.assertEqual(skipped,2)
            with self.assertRaises(FileNotFoundError):
                OpenWrtPasswordVerifier.load_candidates((first,Path(folder)/"missing"))
            cancel=Event();cancel.set()
            with self.assertRaises(InterruptedError):
                OpenWrtPasswordVerifier.load_candidates((first,second),cancel)

    def test_config_roundtrip_legacy_and_explicit_empty(self):
        manager=object.__new__(CaptureSettingsManager)
        normalized=manager.normalize({"openwrt":{"password_dictionaries":["C:/one.txt","C:/two.txt","C:/one.txt"]}})
        self.assertEqual(len(normalized["openwrt"]["password_dictionaries"]),2)
        self.assertEqual(normalized,manager.normalize(normalized))
        old=manager.normalize({"openwrt":{"password_dictionary":"C:/one.txt"}})
        self.assertEqual(len(dictionary_paths(old["openwrt"])),1)
        empty=manager.normalize({"openwrt":{"password_dictionaries":[],"password_dictionary":"C:/one.txt"}})
        self.assertEqual(dictionary_paths(empty["openwrt"]),())
        self.assertEqual(empty["openwrt"]["password_dictionary"],"")


class DictionaryUiTests(unittest.TestCase):
    def test_dictionary_rows_remove_and_order(self):
        from modules.main_pages.packet_capture.openwrt.password_dictionary_editor import PasswordDictionaryEditor
        app=QApplication.instance() or QApplication([])
        editor=PasswordDictionaryEditor()
        editor.append_paths(["C:/a.txt","C:/b.txt","C:/c.txt","C:/a.txt"])
        self.assertEqual(editor.tree.columnCount(),3)
        self.assertEqual(len(editor.paths()),3)
        editor.tree.topLevelItem(1).setSelected(True)
        editor.move_selected(-1)
        self.assertTrue(editor.paths()[0].endswith("b.txt"))
        editor.tree.topLevelItem(1).setSelected(True)
        editor.remove_selected()
        self.assertEqual(len(editor.paths()),1)
        self.assertTrue(editor.paths()[0].endswith("c.txt"))
        editor.deleteLater();app.processEvents()

    def test_settings_page_add_save_and_rebuild(self):
        from modules.main_pages.packet_capture.openwrt.capture_settings_page import CaptureSettingsPage
        app=QApplication.instance() or QApplication([])
        import time
        def wait_preview(page):
            deadline=time.monotonic()+3
            while page._dictionary_job is not None and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertIsNone(page._dictionary_job)
        service=Mock()
        service.verified_history_snapshot.return_value=()
        with tempfile.TemporaryDirectory() as folder:
            first,second=Path(folder)/"one.txt",Path(folder)/"two.txt"
            first.write_text("abcdefgh",encoding="utf-8")
            second.write_text("ijklmnop",encoding="utf-8")
            manager=CaptureSettingsManager(Path(folder)/"settings.json")
            settings=manager.normalize({"openwrt":{"password_dictionary":str(first)}})["openwrt"]
            page=CaptureSettingsPage(service,settings)
            try:
                page.password_dictionary.append_paths([str(second)])
                wait_preview(page)
                collected=page.collect_settings()
                self.assertEqual(len(collected["password_dictionaries"]),2)
                manager.save({"openwrt":collected})
                loaded=manager.load()["openwrt"]
                self.assertEqual(dictionary_paths(loaded),dictionary_paths(collected))
                rebuilt=CaptureSettingsPage(service,loaded)
                try:
                    wait_preview(rebuilt)
                    self.assertEqual(rebuilt._dictionary_paths(),page._dictionary_paths())
                finally:
                    rebuilt.cancel_preview();rebuilt.deleteLater()
            finally:
                page.cancel_preview();page.deleteLater()
                app.processEvents()


class BatchTests(unittest.TestCase):
    def test_real_executor_upload_download_and_delete(self):
        ssh=management.SSH()
        manager=management.RouterManagement(ssh,Mock())
        with tempfile.TemporaryDirectory() as folder:
            jobs=[]
            for name in ("a","b"):
                path=Path(folder)/name;path.write_bytes(name.encode()*100)
                jobs.append(dict(operation="upload",name=name,size=100,
                                 arguments=dict(local=str(path),remote="/"+name)))
            report=Mock()
            value=run_file_batch(manager,jobs,Event(),report,lambda:True)
            self.assertEqual(value["results"],["/a","/b"])
            self.assertFalse(value["error"])
            self.assertEqual(report.call_args.args[0]["completed"],200)
            downloads=[dict(operation="download",name=name,size=100,
                arguments=dict(local=str(Path(folder)/(name+".copy")),remote="/"+name))
                for name in ("a","b")]
            value=run_file_batch(manager,downloads,Event(),Mock(),lambda:True)
            self.assertEqual(len(value["results"]),2)
            self.assertEqual((Path(folder)/"a.copy").read_bytes(),b"a"*100)
            deletions=[dict(operation="delete",name=name,size=1,
                arguments=dict(path="/"+name,expected=manager.identity(ssh.fs.lstat("/"+name))))
                for name in ("a","b")]
            value=run_file_batch(manager,deletions,Event(),Mock(),lambda:True)
            self.assertEqual(value["results"],["/a","/b"])
            self.assertEqual(ssh.fs.files,{"/old":b"original"})

    def test_partial_cancel_failure_and_new_connection(self):
        jobs=[dict(operation="upload",name=name,size=3,arguments=dict(local=name,remote="/"+name))
              for name in ("a","b","c")]
        for mode in ("cancel","failure","connection"):
            manager=Mock();event=Event();valid=[True]
            def transfer(*args,**kwargs):
                if mode=="cancel":event.set()
                if mode=="connection":valid[0]=False
                return kwargs["remote"]
            manager.transfer_file.side_effect=transfer if mode!="failure" else ["/a",OSError("disk full")]
            result=run_file_batch(manager,jobs,event,Mock(),lambda:valid[0])
            self.assertEqual(result["results"],["/a"])
            self.assertTrue(result["cancelled"] if mode=="cancel" else result["error"])
            self.assertEqual(manager.transfer_file.call_count,2 if mode=="failure" else 1)


class FileSelectionTests(unittest.TestCase):
    setUpClass=classmethod(navigation.FileNavigationTests.setUpClass.__func__)
    setUp=navigation.FileNavigationTests.setUp
    tearDown=navigation.FileNavigationTests.tearDown
    result=navigation.FileNavigationTests.result
    entry=staticmethod(navigation.FileNavigationTests.entry)

    def select_remote(self):
        self.page._navigate(True,"/root")
        entries=[self.entry("a"),self.entry("b"),self.entry("c")]
        for entry in entries:entry["path"]="/root/"+entry["name"]
        self.result("/root",entries)
        tree=self.page.remote_tree
        tree.setCurrentItem(tree.topLevelItem(0))
        tree.topLevelItem(1).setSelected(True)
        return tree

    def test_shared_multiselection_submit_and_received_focus(self):
        tree=self.select_remote()
        self.assertEqual(tree.selectionMode(),QAbstractItemView.ExtendedSelection)
        self.page._toggle_view(True)
        self.assertEqual(len(self.page._selected_entries(True)),2)
        self.page._transfer(True)
        key,action,args=self.service.calls[-1]
        self.assertEqual(action,"file_batch")
        self.assertEqual(len(args["jobs"]),2)
        self.page._select_received(True,["/root/a","/root/b"])
        self.assertEqual(len(self.page._selected_entries(True)),2)
        self.assertTrue(self.page._views[True][2].hasFocus())

    def test_batch_delete_and_refresh_preserve_selection(self):
        tree=self.select_remote()
        self.page._refresh(True)
        self.result("/root",[dict(self.entry(name),path="/root/"+name) for name in ("a","b","c")])
        self.assertEqual(len(self.page._selected_entries(True)),2)
        self.page._confirm=Mock(return_value=True)
        self.page._mutate("delete")
        _,action,args=self.service.calls[-1]
        self.assertEqual(action,"file_batch")
        self.assertEqual([job["arguments"]["path"] for job in args["jobs"]],["/root/a","/root/b"])
        self.page._confirm.assert_called_once()

    def test_filter_excludes_hidden_selected_files_from_batch(self):
        self.select_remote()
        self.page._search[True].setText("b")
        self.assertEqual([entry["name"] for entry in self.page._selected_entries(True)],["b"])


class ProgressTests(unittest.TestCase):
    def test_endpoints_clipped_for_value_and_busy(self):
        app=QApplication.instance() or QApplication([])
        for scale in (1,1.25,1.5,1.75):
            for background,chunk in (("#dce5ef","#3f91d1"),("#111315","#1687d8")):
                bar=RoundedProgressBar()
                height=round(8*scale)
                bar.resize(round(220*scale),height);bar.setTextVisible(False)
                bar.setStyleSheet(f"QProgressBar {{background:{background};border:none;border-radius:{height/2}px;}} QProgressBar::chunk {{background:{chunk};border-radius:{height/2}px;}}")
                bar.show()
                for maximum,value in ((100,1),(100,50),(100,100),(0,0)):
                    bar.setRange(0,maximum);bar.setValue(value)
                    app.processEvents()
                    import time
                    time.sleep(0.025)
                    app.processEvents()
                    image=bar.grab().toImage()
                    for x in (0,bar.width()-1):
                        self.assertNotEqual(image.pixelColor(x,0).name(),chunk)
                bar.close();bar.deleteLater()
        app.processEvents()


if __name__=="__main__":
    unittest.main()
