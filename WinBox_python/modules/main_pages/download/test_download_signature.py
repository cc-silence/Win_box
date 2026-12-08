"""Offline and Qt regression checks for download signature display."""
import base64
import json
from pathlib import Path
import subprocess
import tempfile
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from PySide6.QtCore import QEvent, QCoreApplication, QThread
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTableWidget, QWidget

from modules.platform_services import file_signature as platform
from modules.main_pages.download import download_signature_controller as ui
from modules.main_pages.status_widget_factory import build_status_widget
from modules.main_pages.download.download_status import STATUS_DONE, STATUS_DOWNLOADING
from modules.main_pages.software_download_page import SoftwareDownloadPage

class PlatformTests(unittest.TestCase):
    def test_windows_results_are_not_confused(self):
        for status, expected in (("Valid", "valid"), ("NotSigned", "unsigned"),
                                 ("HashMismatch", "invalid"), ("NotTrusted", "unavailable"),
                                 ("UnknownError", "unavailable"), ("NotSupportedFileFormat", "unsupported")):
            with self.subTest(status=status):
                result=platform.classify_signature({"status":status,"publisher":"Vendor"})
                self.assertEqual(result["status"],expected)

    def test_archives_and_cancel_do_not_start_process(self):
        with patch.object(platform.subprocess,"Popen") as launch:
            self.assertEqual(platform.inspect_signature("file.zip")["status"],"unsupported")
            cancel=Event();cancel.set()
            self.assertEqual(platform.inspect_signature("file.exe",cancel)["status"],"cancelled")
            launch.assert_not_called()

    def test_real_command_quotes_literal_path_and_hides_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"vendor's [installer].exe";path.write_bytes(b"fixture")
            process=Mock(returncode=0)
            process.communicate.return_value=(json.dumps({"status":"Valid","publisher":"Vendor"}).encode(),b"")
            process.poll.return_value=0
            with patch.object(platform.subprocess,"Popen",return_value=process) as launch:
                result=platform.inspect_signature(path)
            self.assertEqual(result["status"],"valid")
            self.assertEqual(result["publisher"],"Vendor")
            args=launch.call_args.args[0]
            script=base64.b64decode(args[-1]).decode("utf-16-le")
            self.assertIn(str(path.resolve()).replace("'","''"),script)
            self.assertIn("-LiteralPath",script)
            self.assertNotIn("-ExecutionPolicy",args)
            self.assertTrue(launch.call_args.kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
            process.kill.assert_not_called()
            environment=launch.call_args.kwargs["env"]
            self.assertEqual(sum(key.casefold()=="psmodulepath" for key in environment),1)
            self.assertEqual(environment["PSModulePath"],str(Path(args[0]).parent/"Modules"))

    def test_timeout_and_cancellation_kill_only_owned_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"fixture.exe";path.touch()
            for cancel_during_run in (False,True):
                cancel=Event()
                process=Mock(returncode=None)
                process.poll.return_value=None
                if cancel_during_run:
                    def communicate(**kwargs):
                        cancel.set()
                        if kwargs.get("timeout")==5:return b"",b""
                        raise subprocess.TimeoutExpired("powershell",0.25)
                    process.communicate.side_effect=communicate
                else:
                    process.communicate.return_value=(b"",b"")
                with patch.object(platform.subprocess,"Popen",return_value=process):
                    result=platform.inspect_signature(path,cancel,timeout=30 if cancel_during_run else 0)
                self.assertEqual(result["status"],"cancelled" if cancel_during_run else "unavailable")
                process.kill.assert_called_once()

    def test_file_change_and_invalid_output_cannot_be_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"fixture.exe";path.touch()
            process=Mock(returncode=0);process.poll.return_value=0
            def communicate(**kwargs):
                path.write_bytes(b"changed")
                return b'{"status":"Valid"}',b""
            process.communicate.side_effect=communicate
            with patch.object(platform.subprocess,"Popen",return_value=process):
                self.assertEqual(platform.inspect_signature(path)["status"],"unavailable")
            process.communicate.side_effect=None;process.communicate.return_value=(b"not-json",b"")
            with patch.object(platform.subprocess,"Popen",return_value=process):
                self.assertEqual(platform.inspect_signature(path)["status"],"unavailable")

class DownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.page=QWidget()
        self.row={"id":"fixture","status":STATUS_DONE,"node":{}}
        self.page.row_by_id={"fixture":self.row}
        self.page._row_for_data=lambda row:0
        self.page.table=SimpleNamespace(setCellWidget=Mock())
        self.page._build_status_widget=Mock(return_value="widget")
        self.page._row_builder=SimpleNamespace(refresh_status_widget=Mock())
        self.controller=ui.DownloadSignatureController(self.page)

    def tearDown(self):
        self.controller.close()
        if self.controller._executor:self.controller._executor.shutdown(wait=True,cancel_futures=True)
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)

    def pump_until(self,predicate):
        deadline=time.monotonic()+3
        while not predicate() and time.monotonic()<deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(predicate())

    def test_background_completion_and_multi_file_aggregation(self):
        ui_thread=QThread.currentThread()
        observed=[]
        def inspect(path,**kwargs):
            observed.append(QThread.currentThread()!=ui_thread)
            return {"status":"valid" if path.endswith(".exe") else "unsigned","publisher":"Vendor"}
        with patch.object(ui,"inspect_signature",side_effect=inspect):
            self.controller.start(self.row,["one.exe","two.dll"])
            self.pump_until(lambda:not self.controller._jobs)
        self.assertTrue(all(observed))
        self.assertNotEqual(self.row["_download_signature"]["theme"],"done")
        self.assertIn("one.exe",self.row["_download_signature"]["detail"])
        self.assertIn("two.dll",self.row["_download_signature"]["detail"])
        self.page._row_builder.refresh_status_widget.assert_has_calls([unittest.mock.call(self.row),unittest.mock.call(self.row)])

    def test_cancel_and_late_result_do_not_overwrite_new_download(self):
        gate=Event()
        def inspect(*args,**kwargs):
            gate.wait(2)
            return {"status":"valid"}
        with patch.object(ui,"inspect_signature",side_effect=inspect):
            self.controller.start(self.row,["one.exe"])
            token=self.controller._jobs["fixture"]["token"]
            self.controller.cancel("fixture")
            self.row["status"]=STATUS_DOWNLOADING
            self.row.pop("_download_signature",None)
            self.controller._finish("fixture",token,[("one.exe",{"status":"valid"})])
            gate.set()
        self.assertNotIn("_download_signature",self.row)

    def test_reload_rejects_old_row_and_all_archives_skip_workers(self):
        self.controller.start(self.row,["one.zip","two.7z"])
        self.assertIsNone(self.controller._executor)
        self.assertNotEqual(self.row["_download_signature"]["theme"],"done")
        self.controller._jobs["fixture"]={"token":"old","row":self.row}
        self.page.row_by_id["fixture"]=dict(self.row)
        self.controller._finish("fixture","old",[("one.exe",{"status":"valid"})])
        self.assertNotEqual(self.row["_download_signature"]["theme"],"done")

    def test_state_change_clears_signature_and_cancels_job(self):
        row={"id":"fixture","status":STATUS_DONE,"_download_signature":{"text":"old"}}
        page=SimpleNamespace(_signature_controller=SimpleNamespace(cancel=Mock()),
            _auto_action_coordinator=SimpleNamespace(stop=Mock()),_row_for_data=lambda row:None,
            _row_builder=SimpleNamespace(refresh_status_widget=Mock()))
        SoftwareDownloadPage._set_status(page,row,STATUS_DOWNLOADING)
        self.assertNotIn("_download_signature",row)
        page._signature_controller.cancel.assert_called_once_with("fixture")

    def test_download_completion_checks_only_complete_file(self):
        from modules.main_pages.download.download_task_status import DownloadTaskStatusCoordinator
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"installer.exe";path.touch()
            row={"id":"fixture","node":{"name":"fixture"}}
            page=MagicMock();page.row_by_id={"fixture":row};page._download_tasks={}
            operations=SimpleNamespace(_page=page)
            coordinator=DownloadTaskStatusCoordinator(operations)
            task=SimpleNamespace(software_id="fixture",status="complete",filename=path.name,save_dir=tmp)
            with patch("modules.main_pages.download.download_task_status.refresh_download_size"):
                coordinator.on_task_completed(task)
                page._signature_controller.start.assert_called_once_with(row,[path])
                page._signature_controller.start.reset_mock()
                path.with_suffix(".exe.aria2").touch()
                coordinator.on_task_completed(task)
                page._signature_controller.start.assert_not_called()

    def test_multi_completion_checks_entire_selected_batch(self):
        from modules.main_pages.download.download_operations import DownloadOperationsCoordinator
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            for filename in ("one.exe","two.cab"):(directory/filename).touch()
            downloads=[{"filename":"one.exe"},{"filename":"two.cab"}]
            row={"id":"fixture","node":{"name":"fixture"},"_multi_downloads":downloads,
                 "_multi_download_index":1,"_multi_download_results":{"completed":["one","two"]}}
            page=MagicMock()
            coordinator=DownloadOperationsCoordinator.__new__(DownloadOperationsCoordinator)
            coordinator._page=page
            coordinator._software_download_dir=lambda row:directory
            coordinator._advance_multi_download("fixture",row)
            page._signature_controller.start.assert_called_once_with(row,[directory/"one.exe",directory/"two.cab"])

    def test_status_column_keeps_directory_button_and_uses_theme(self):
        for status in ("valid","unsigned","invalid","unavailable","unsupported"):
            for light in (False,True):
                row={"id":"fixture","status":STATUS_DONE,"node":{},
                    "_download_signature":ui.signature_summary([("one.exe",{"status":status,"publisher":"Vendor"})])}
                frame=build_status_widget(row,None,light,None,None,{})
                labels=frame.findChildren(QLabel,"downloadStatusLabel")
                self.assertEqual(len(labels),1)
                self.assertEqual(labels[0].text(),ui.LABELS[status])
                self.assertTrue(labels[0].toolTip())
                self.assertEqual(labels[0].property("downloadStatus"),row["_download_signature"]["theme"])
                self.assertEqual(len(frame.findChildren(QPushButton)),1)
                frame.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)

if __name__=="__main__":unittest.main()
