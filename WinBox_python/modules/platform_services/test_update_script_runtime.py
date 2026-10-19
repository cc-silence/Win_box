"""交互脚本与输出日志回归；不运行真实安装器或触发 UAC。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from modules.platform_services.update_script_runtime import script_needs_console,run_visible_script
from modules.update_services import strategy_executor as strategy
from scripts import python_script_host as host

class ScriptRuntimeTests(unittest.TestCase):
    def test_bat_input_and_comments_and_gbk(self):
        with tempfile.TemporaryDirectory() as directory:
            script=Path(directory)/"test.bat"
            for content,expected in (("rem choice /c yn\n:: pause\necho choice\nset /p v=<input.txt",False),
                                     ("choice /c yn /m \"保留书签？\"",True),
                                     ("set /p port=请输入端口：",True)):
                script.write_bytes(content.encode("gbk"))
                self.assertEqual(script_needs_console(script),expected)
            script.write_text("echo background\n",encoding="utf-8")
            self.assertFalse(script_needs_console(script))

    def test_python_input_detection_uses_syntax_not_comments(self):
        with tempfile.TemporaryDirectory() as directory:
            script=Path(directory)/"test.py"
            script.write_text("# input('comment')\nprint('input() text')",encoding="utf-8")
            self.assertFalse(script_needs_console(script))
            script.write_text("value=input('prompt')",encoding="utf-8")
            self.assertTrue(script_needs_console(script))

    def test_visible_console_keeps_standard_input_and_output(self):
        with patch("modules.platform_services.update_script_runtime.subprocess.run") as run:
            run_visible_script("cmd.exe /c fixture","C:/fixture")
        self.assertEqual(run.call_args.kwargs["creationflags"],subprocess.CREATE_NEW_CONSOLE)
        self.assertNotIn("capture_output",run.call_args.kwargs)

    def test_actual_firefox_and_tor_scripts_are_interactive_bitvise_is_not(self):
        root=Path(__file__).resolve().parents[2]/"user_scripts/update"
        for name in ("火狐浏览器_ESR_自定义更新.bat","Tor浏览器_更新.bat"):
            self.assertTrue(script_needs_console(root/name))
        self.assertFalse(script_needs_console(root/"更新_BitviseSSH.py"))

    def test_interactive_bat_visible_for_normal_and_elevated_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);script=root/"interactive.bat";script.write_text("choice /c yn",encoding="utf-8")
            for admin in (True,False):
                config={"update_script":str(script),"update_script_type":"bat","require_admin":admin}
                with patch.object(strategy,"ensure_update_workspace",return_value=root),patch.object(strategy,"run_elevated",return_value=(True,0)) as elevate,patch.object(strategy,"run_visible_script",return_value=subprocess.CompletedProcess([],0)) as visible,patch.object(strategy.StrategyExecutor,"_run_bat_streaming") as hidden:
                    self.assertTrue(strategy.StrategyExecutor._run_custom_script(root/"package.exe",config,"fixture")[0])
                    hidden.assert_not_called()
                    if admin:self.assertTrue(elevate.call_args.kwargs["show_window"])
                    else:visible.assert_called_once()

    def test_logged_source_host_preserves_unicode_arguments_exitcode_and_error(self):
        with tempfile.TemporaryDirectory(prefix="WinBox script fixture ") as directory:
            root=Path(directory);script=root/"fixture.py";log=root/"output.log"
            script.write_text("import sys,json\nprint(json.dumps({'error':'测试错误','args':sys.argv[1:]},ensure_ascii=False))\nraise SystemExit(7)",encoding="utf-8")
            command=host.build_logged_python_script_command(script,["a b","参数"],log)
            result=subprocess.run(command,timeout=10,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode,7)
            value=json.loads(log.read_text(encoding="utf-8"))
            self.assertEqual(value["args"],["a b","参数"])
            self.assertEqual(value["error"],"测试错误")

    def test_elevated_python_failure_reaches_ui_and_diagnostic_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);script=root/"fixture.py"
            script.write_text("import json\nprint(json.dumps({'success':False,'error':'fixture detail'}))\nraise SystemExit(1)",encoding="utf-8")
            config={"update_script":str(script),"update_script_type":"python","require_admin":True}
            def launch(exe,args,**kwargs):
                import shlex
                parts=[s.strip('"') for s in shlex.split(args,posix=False)]
                result=subprocess.run([str(exe),*parts],timeout=10,creationflags=subprocess.CREATE_NO_WINDOW)
                return True,result.returncode
            with patch.object(strategy,"ensure_update_workspace",return_value=root),patch.object(strategy,"run_elevated",side_effect=launch):
                success,message=strategy.StrategyExecutor._run_custom_script(root/"package.exe",config,"fixture")
            self.assertFalse(success)
            self.assertIn("fixture detail",message)
            self.assertIn("elevated-script.log",message)
            from user_scripts.update.diagnostic_paths import diagnostic_log_path
            diagnostic_log_path(root,"elevated-script.log").unlink(missing_ok=True)

    def test_frozen_log_mode_uses_same_script_host(self):
        with patch.object(host,"is_frozen_app",return_value=True),patch.object(host,"build_python_script_command",return_value=["WinBoxScriptHost.exe","fixture.py","arg"]):
            command=host.build_logged_python_script_command("fixture.py",["arg"],"out.log")
        self.assertEqual(command,["WinBoxScriptHost.exe",host.SCRIPT_LOG_ARG,"out.log","fixture.py","arg"])

if __name__=="__main__":unittest.main()
