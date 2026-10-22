"""Real native launcher controls and isolated worker failure presentation."""
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
NATIVE=ROOT/'bin/update_launcher/WinBoxUpdater.exe'
WORKER=Path(os.environ.get('WINBOX_TEST_UPDATE_WORKER',str(ROOT/'build/native-update-test/WinBoxUpdateWorker.exe')))

@unittest.skipUnless(NATIVE.is_file() and WORKER.is_file(),'Build the isolated native launcher and update worker first')
class NativeLauncherTests(unittest.TestCase):
    def test_dark_light_scaled_controls_and_close_guard(self):
        for theme in ('dark.qss','light.qss'):
            for scale in ('100','150','200'):
                result=subprocess.run([str(NATIVE),'--self-test',theme,scale],timeout=8,creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(result.returncode,0)

    def test_worker_failure_stays_visible_until_user_closes(self):
        user=C.WinDLL('user32');callback_type=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
        user.EnumWindows.argtypes=[callback_type,W.LPARAM];user.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
        user.GetClassNameW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
        user.GetWindowTextW.argtypes=[W.HWND,W.LPWSTR,C.c_int];user.IsWindow.argtypes=[W.HWND]
        user.SendMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];user.SendMessageW.restype=C.c_ssize_t
        user.FindWindowExW.argtypes=[W.HWND,W.HWND,W.LPCWSTR,W.LPCWSTR];user.FindWindowExW.restype=W.HWND
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'WinBox.exe').write_bytes(b'not executed')
            config=root/'config/settings.ini';config.parent.mkdir();config.write_bytes(b'[ui]\r\ntheme=keep\r\n')
            stage=root/'.winbox-update'/('a'*64);stage.mkdir(parents=True)
            shutil.copy2(NATIVE,stage/NATIVE.name);shutil.copy2(WORKER,stage/WORKER.name)
            job=stage/'job.json';job.write_text(json.dumps({'parent_pid':os.getpid(),'show_progress':True}),encoding='utf-8')
            proc=subprocess.Popen([str(stage/NATIVE.name),str(job),'light.qss','100'],creationflags=subprocess.CREATE_NO_WINDOW)
            found=[]
            def owned(hwnd,_):
                pid=W.DWORD();user.GetWindowThreadProcessId(hwnd,C.byref(pid))
                name=C.create_unicode_buffer(256);user.GetClassNameW(hwnd,name,256)
                if pid.value==proc.pid and name.value=="WinBoxNativeUpdateLauncher":found.append(hwnd);return False
                return True
            callback=callback_type(owned)
            try:
                deadline=time.monotonic()+15
                while time.monotonic()<deadline and not found:user.EnumWindows(callback,0);time.sleep(0.02)
                self.assertTrue(found,'Native window not ready');hwnd=found[0]
                while time.monotonic()<deadline and not (stage/'result.json').is_file():time.sleep(0.02)
                self.assertTrue((stage/'result.json').is_file(),'Worker did not return a result')
                result=json.loads((stage/'result.json').read_bytes());self.assertEqual(result['status'],'failed')
                self.assertFalse(result['safe_to_restart']);self.assertIn('does not belong',result['error'])
                edit=user.FindWindowExW(hwnd,None,'EDIT',None);self.assertTrue(edit)
                text=C.create_unicode_buffer(16000)
                while time.monotonic()<deadline:
                    user.SendMessageW(edit,0x0d,len(text),C.addressof(text))
                    if 'does not belong' in text.value:break
                    time.sleep(0.02)
                self.assertIn('does not belong',text.value);self.assertTrue(user.IsWindow(hwnd))
                self.assertEqual(config.read_bytes(),b'[ui]\r\ntheme=keep\r\n')
                user.SendMessageW(hwnd,0x10,0,0);self.assertEqual(proc.wait(timeout=8),1)
            finally:
                if proc.poll() is None:
                    if found:user.SendMessageW(found[0],0x10,0,0)
                    try:proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait()

if __name__=='__main__':unittest.main()
