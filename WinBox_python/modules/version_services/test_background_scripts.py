"""公共后台脚本的真实 Windows 控制台继承验证，不联网或安装软件。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.platform_services import runtime
from modules.version_services.script_runner import ScriptRunner

PROBE = """import ctypes,json
k=ctypes.WinDLL('kernel32');k.GetConsoleWindow.restype=ctypes.c_void_p
u=ctypes.WinDLL('user32');u.IsWindowVisible.argtypes=[ctypes.c_void_p]
w=k.GetConsoleWindow();print(json.dumps({'console':w,'visible':bool(u.IsWindowVisible(w))}))
"""


@unittest.skipUnless(sys.platform=='win32','Windows console contract')
class BackgroundScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.leaf=self.root/'child.py';self.leaf.write_bytes(PROBE.encode('utf-8'))
        self.python=Path(sys.executable).with_name('python.exe')
        self.runner=ScriptRunner()

    def test_options_create_hidden_inheritable_console(self):
        options=runtime.background_script_options()
        self.assertEqual(options['creationflags'],subprocess.CREATE_NEW_CONSOLE)
        self.assertFalse(options['creationflags'] & subprocess.CREATE_NO_WINDOW)
        self.assertTrue(options['startupinfo'].dwFlags & subprocess.STARTF_USESHOWWINDOW)
        self.assertEqual(options['startupinfo'].wShowWindow,subprocess.SW_HIDE)

    def test_source_pythonw_and_frozen_host_command(self):
        original=[str(self.python.with_name('pythonw.exe')),'script.py','--arch','x64']
        self.assertEqual(runtime.background_script_command(original),[str(self.python),*original[1:]])
        self.assertTrue(original[0].endswith('pythonw.exe'))
        frozen=['resources/WinBoxScriptHost.exe','script.py']
        self.assertEqual(runtime.background_script_command(frozen),frozen)
        with patch.object(Path,'is_file',return_value=False):
            with self.assertRaises(FileNotFoundError):runtime.background_script_command(original)

    def test_pythonw_entry_and_unmodified_child_share_hidden_console(self):
        script=self.root/'parent.py'
        script.write_bytes(("import subprocess,sys,json,ctypes\n"
            "k=ctypes.WinDLL('kernel32');k.GetConsoleWindow.restype=ctypes.c_void_p\n"
            f"child=subprocess.run([sys.executable,{str(self.leaf)!r}],capture_output=True,text=True,timeout=5)\n"
            "print(json.dumps({'parent':k.GetConsoleWindow(),'child':json.loads(child.stdout)}))\n").encode('utf-8'))
        command=[str(self.python.with_name('pythonw.exe')),str(script)]
        with patch('modules.version_services.script_runner.build_python_script_command',return_value=command):
            ok,output=self.runner._run_python(script,15000)
        self.assertTrue(ok,output)
        result=json.loads(output)
        self.assertTrue(result['parent'])
        self.assertEqual(result['parent'],result['child']['console'])
        self.assertFalse(result['child']['visible'])

    def test_bat_child_without_hidden_flags(self):
        script=self.root/'parent.bat'
        script.write_bytes(('@echo off\r\n'+subprocess.list2cmdline([str(self.python),str(self.leaf)])+'\r\n').encode('ascii'))
        ok,output=self.runner._run_bat(script,15000)
        self.assertTrue(ok,output)
        result=json.loads(output);self.assertTrue(result['console']);self.assertFalse(result['visible'])

    def test_bat_powershell_grandchild_without_hidden_flags(self):
        script=self.root/'parent.bat'
        command=f'powershell.exe -NoProfile -NonInteractive -Command "& \'{self.python}\' \'{self.leaf}\'"'
        script.write_bytes(('@echo off\r\n'+command+'\r\n').encode('ascii'))
        ok,output=self.runner._run_bat(script,15000)
        self.assertTrue(ok,output)
        result=json.loads(output);self.assertTrue(result['console']);self.assertFalse(result['visible'])

    def test_real_curl_output_from_ordinary_child_launch(self):
        curl=Path(__file__).resolve().parents[2]/'bin/curl/curl.exe'
        script=self.root/'curl.py'
        script.write_bytes(("import subprocess,json\n"+f"r=subprocess.run([{str(curl)!r},'--version'],capture_output=True,text=True,timeout=5)\n"+
            "print(json.dumps({'exit':r.returncode,'curl':r.stdout.startswith('curl ')}))\n").encode('utf-8'))
        ok,output=self.runner._run_python(script,15000)
        self.assertTrue(ok,output);self.assertEqual(json.loads(output),{'exit':0,'curl':True})

    def test_nonzero_json_and_stderr_are_preserved(self):
        script=self.root/'failed.py'
        script.write_bytes(b'import json,sys;print(json.dumps({"success":False,"error":"fixture"}));sys.exit(7)')
        ok,output=self.runner._run_python(script,15000)
        self.assertTrue(ok);self.assertEqual(json.loads(output)['error'],'fixture')
        script.write_bytes(b'import sys;sys.stderr.write("fixture stderr");sys.exit(7)')
        ok,output=self.runner._run_python(script,15000)
        self.assertFalse(ok);self.assertIn('fixture stderr',output)

    def test_timeout_still_finishes(self):
        script=self.root/'sleep.py';script.write_bytes(b'import time;time.sleep(5)')
        ok,output=self.runner._run_python(script,100)
        self.assertFalse(ok);self.assertIn('超时',output)
