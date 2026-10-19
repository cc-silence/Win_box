"""Native system controls and bounded installation events; no Qt runtime copies."""
import ctypes as C
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from modules.platform_services.app_update_native import ProgressBridge,run_progress,smoke_test
from modules.platform_services.native_update_window import NativeUpdateWindow

class NativeUpdateTests(unittest.TestCase):
    def test_bounded_progress_always_delivers_final_result(self):
        wakes=[];bridge=ProgressBridge(lambda:wakes.append(True))
        for value in range(20000):bridge.publish(progress={"phase":"installing","completed":value,"total":20000})
        bridge.publish(result={"status":"applied"})
        self.assertEqual(len(wakes),1)
        progress,result=bridge.take();self.assertEqual(progress["completed"],19999)
        self.assertEqual(result["status"],"applied")
        bridge.publish(progress={"phase":"restarting"});self.assertEqual(len(wakes),2)

    def test_native_controls_progress_and_close_guard(self):
        self.assertEqual(smoke_test(),0)

    def test_backend_runs_in_worker_and_success_closes_window(self):
        with tempfile.TemporaryDirectory() as folder:
            job=Path(folder)/"job.json";job.write_text(json.dumps({"appearance":{"theme":"light.qss"}}),encoding="utf-8")
            main=threading.get_ident();calls=[]
            def install(path,notify):
                calls.append(threading.get_ident());notify({"phase":"backup","completed":1,"total":2})
                return {"status":"applied","safe_to_restart":True}
            self.assertEqual(run_progress(job,visible=False,task=install),0)
            self.assertNotEqual(calls,[main])
            self.assertFalse((Path(folder)/"ui-runtime").exists())

    def test_failure_stays_open_until_explicit_close(self):
        actual=NativeUpdateWindow.finish;seen=[]
        def finish(window,result):
            actual(window,result);self.assertFalse(window.running)
            self.assertTrue(window.user.IsWindow(window.hwnd));seen.append(result["error"])
            window.user.SendMessageW(window.hwnd,0x10,0,0)
        with tempfile.TemporaryDirectory() as folder:
            job=Path(folder)/"job.json";job.write_text("{}",encoding="utf-8")
            with patch.object(NativeUpdateWindow,"finish",finish):
                code=run_progress(job,visible=False,task=lambda *_:{"status":"failed","error":"rollback completed","safe_to_restart":True})
            self.assertEqual(code,0);self.assertEqual(seen,["rollback completed"])

    def test_native_resources_released_and_scaled_height(self):
        user=C.WinDLL("user32");kernel=C.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype=C.c_void_p
        user.GetGuiResources.argtypes=[C.c_void_p,C.c_uint];user.GetGuiResources.restype=C.c_uint
        process=kernel.GetCurrentProcess()
        NativeUpdateWindow(visible=False).dispose()
        baseline=user.GetGuiResources(process,0)
        for scale in (100,125,150,175,200):
            window=NativeUpdateWindow({"theme":"dark.qss","scale":scale},visible=False)
            try:
                from ctypes import wintypes as W
                rect=W.RECT();window.user.GetClientRect(window.bar,C.byref(rect))
                self.assertEqual(rect.bottom,window.px(6));self.assertIsNone(window.callback_error)
            finally:window.dispose()
        self.assertLessEqual(user.GetGuiResources(process,0),baseline+1)

if __name__=="__main__":unittest.main()
