"""进程退出竞态回归；真实关闭仅使用本测试创建的 Python 子进程。"""
import ctypes
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import MagicMock, patch
from modules.platform_services import cleanup_processes as process

class CloseRaceTests(unittest.TestCase):
    def test_old_errors_do_not_survive_successful_final_check(self):
        rows=[dict(pid=str(i),name="msedge.exe") for i in (10,11,12)]
        errors=[process.ProcessCloseError("session",n) for n in (31,87,5)]
        with patch.object(process,"list_processes_by_names",side_effect=[rows,[]]), patch.object(process,"_terminate_verified",side_effect=errors):
            result=process.stop_confirmed_software({"msedge.exe"},threading.Event())
        self.assertEqual(result,dict(remaining=[],failures=[],diagnostics=[]))

    def test_snapshot_of_already_exited_process_is_not_failure(self):
        row=dict(pid="10",name="msedge.exe")
        with patch.object(process,"list_processes_by_names",return_value=[row]), patch.object(process,"_terminate_verified",side_effect=process.ProcessCloseError("session",31)), patch.object(process,"_is_alive",return_value=False):
            result=process.stop_confirmed_software({"msedge.exe"},threading.Event())
        self.assertFalse(result["remaining"])
        self.assertFalse(result["failures"])

    def test_real_access_denied_is_reported_with_stage_and_chinese_advice(self):
        row=dict(pid="10",name="msedge.exe")
        with patch.object(process,"list_processes_by_names",return_value=[row]), patch.object(process,"_terminate_verified",side_effect=process.ProcessCloseError("get termination permission",5)), patch.object(process,"_is_alive",return_value=True):
            result=process.stop_confirmed_software({"msedge.exe"},threading.Event())
        self.assertEqual(result["remaining"],["msedge.exe"])
        self.assertEqual(result["diagnostics"][0]["code"],5)
        self.assertIn("管理员",result["failures"][0])
        self.assertNotIn("WinError",result["failures"][0])

    def test_terminate_denied_after_exit_is_success(self):
        api=MagicMock()
        api.OpenProcess.return_value=123
        api.ProcessIdToSessionId.return_value=1
        api.WaitForSingleObject.return_value=258
        api.TerminateProcess.return_value=0
        def image(handle,flags,buffer,length):
            buffer.value="C:/browser/msedge.exe";return 1
        api.QueryFullProcessImageNameW.side_effect=image
        with patch.object(process,"_api",return_value=api), patch.object(process,"_handle_alive",side_effect=[True,False]), patch.object(ctypes,"get_last_error",return_value=5):
            process._terminate_verified(10,"msedge.exe",100)
        api.CloseHandle.assert_called_once_with(123)

    def test_session_error_after_exit_is_success(self):
        api=MagicMock();api.OpenProcess.return_value=123
        api.ProcessIdToSessionId.side_effect=[1,0]
        with patch.object(process,"_api",return_value=api), patch.object(process,"_handle_alive",side_effect=[True,False]), patch.object(ctypes,"get_last_error",return_value=31):
            process._terminate_verified(10,"msedge.exe",100)
        api.TerminateProcess.assert_not_called()
        api.CloseHandle.assert_called_once_with(123)

    def test_final_check_only_requests_query_permissions_and_never_hides_denied(self):
        api=MagicMock();api.OpenProcess.return_value=0
        with patch.object(process,"_api",return_value=api), patch.object(ctypes,"get_last_error",return_value=5):
            self.assertTrue(process._is_alive(10))
        api.OpenProcess.assert_called_once_with(0x1000,False,10)

    def test_native_close_own_child_and_already_exited_child(self):
        child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(20)"],creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            process._terminate_verified(child.pid,Path(sys.executable).name,2000)
            child.wait(timeout=3)
            self.assertIsNotNone(child.returncode)
            process._terminate_verified(child.pid,Path(sys.executable).name,100)
        finally:
            if child.poll() is None:
                child.kill();child.wait(timeout=3)

if __name__=="__main__":unittest.main()
