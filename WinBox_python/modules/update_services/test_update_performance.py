"""Offline update regression; no real installs or process termination."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from modules.update_services import signature_verification as sig
from modules.update_services.process_actions import configured_running_processes
from modules.platform_services import process_service as processes

class SignatureTests(unittest.TestCase):
    def test_reuse_change_and_publisher(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"package.exe"; p.write_bytes(b"original")
            config={"signature_publisher":"vendor"}
            with patch.object(sig,"inspect_signature",return_value={"status":"valid","publisher":"Independent vendor"}) as run:
                self.assertTrue(sig.verify_signature(p,config,"fixture")[0])
                self.assertTrue(sig.verify_signature(p,dict(config),"fixture")[0])
                self.assertEqual(run.call_count,1)
                p.write_bytes(b"replacement content")
                self.assertTrue(sig.verify_signature(p,config,"fixture")[0])
                config["signature_publisher"]="another vendor"
                self.assertTrue(sig.verify_signature(p,config,"fixture")[0])
                self.assertEqual(run.call_count,2)
                identity,issued=config[sig.RECEIPT_KEY]
                config[sig.RECEIPT_KEY]=(identity,issued-301)
                self.assertTrue(sig.verify_signature(p,config,"fixture")[0])
                self.assertEqual(run.call_count,3)

    def test_failure_timeout_and_change_during_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"package.exe"; p.touch()
            for result in ("invalid","unavailable"):
                config={}
                with patch.object(sig,"inspect_signature",return_value={"status":result}) as run:
                    self.assertFalse(sig.verify_signature(p,config,"fixture")[0])
                    self.assertFalse(sig.verify_signature(p,config,"fixture")[0])
                    self.assertEqual(run.call_count,2)
                self.assertNotIn(sig.RECEIPT_KEY,config)
            with patch.object(sig,"inspect_signature",side_effect=subprocess.TimeoutExpired("ps",60)):
                self.assertFalse(sig.verify_signature(p,{},"fixture")[0])
            def change(*args,**kwargs):
                p.write_bytes(b"changed")
                return {"status":"valid","publisher":"Independent vendor"}
            config={}
            with patch.object(sig,"inspect_signature",side_effect=change):
                self.assertFalse(sig.verify_signature(p,config,"fixture")[0])
            self.assertNotIn(sig.RECEIPT_KEY,config)

class ProcessTests(unittest.TestCase):
    def test_native_snapshot_exact_names_and_handle_cleanup(self):
        import ctypes
        from unittest.mock import Mock
        entries=iter([("a.exe",12),("B.EXE",13),("not-a.exe",14)])
        def next_entry(handle, pointer):
            try:name,pid=next(entries)
            except StopIteration:
                ctypes.set_last_error(18)
                return False
            pointer._obj.szExeFile=name;pointer._obj.th32ProcessID=pid
            return True
        kernel=SimpleNamespace(CreateToolhelp32Snapshot=Mock(return_value=123),
            Process32FirstW=next_entry,Process32NextW=next_entry,CloseHandle=Mock())
        with patch.object(processes,"is_windows",return_value=True),patch.object(processes,"_configured_kernel32",return_value=kernel),patch.object(processes.subprocess,"check_output",side_effect=AssertionError("No external query")):
            result=configured_running_processes({"check_process":True,"process_names":"a.exe;A.exe;b.exe"})
        self.assertEqual(result,[{"name":"a.exe","pid":"12"},{"name":"B.EXE","pid":"13"}])
        kernel.CreateToolhelp32Snapshot.assert_called_once_with(2,0)
        kernel.CloseHandle.assert_called_once_with(123)

    def test_snapshot_error_is_not_empty_result_and_handle_is_closed(self):
        import ctypes
        from unittest.mock import Mock
        def fail(*args):ctypes.set_last_error(5);return False
        kernel=SimpleNamespace(CreateToolhelp32Snapshot=Mock(return_value=123),
            Process32FirstW=fail,CloseHandle=Mock())
        with patch.object(processes,"is_windows",return_value=True),patch.object(processes,"_configured_kernel32",return_value=kernel):
            with self.assertRaises(OSError):processes.list_processes_by_names(["a.exe"])
        kernel.CloseHandle.assert_called_once_with(123)

class PreflightTests(unittest.TestCase):
    def test_background_result_survives_normalization_and_core_reuses_it(self):
        from modules.main_pages.update_process_preflight_worker import UpdateProcessPreflightWorker
        from modules.main_pages.update_signature_preflight import confirm_update_signature
        from modules.config_services.software_items_manager import SoftwareItemsConfigManager
        from modules.update_services.strategy_executor import StrategyExecutor
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"package.exe";path.touch()
            config={"verify_signature":True,"signature_publisher":"vendor"}
            worker=UpdateProcessPreflightWorker("fixture",config,package_path=path)
            results=[];worker.scan_finished.connect(lambda sid,plan:results.append(plan))
            with patch("modules.main_pages.update_process_preflight_worker.build_process_close_plan",return_value={}),patch.object(sig,"inspect_signature",return_value={"status":"valid","publisher":"Independent vendor"}) as query:
                worker.run()
                self.assertEqual(len(results),1)
                config.update(results[0])
                self.assertEqual(confirm_update_signature(path,config,"fixture",None,""),(True,False))
                normalized=SoftwareItemsConfigManager.normalize_update_config(SoftwareItemsConfigManager.__new__(SoftwareItemsConfigManager),config)
                self.assertTrue(StrategyExecutor._verify_signature(path,normalized,"fixture")[0])
                self.assertEqual(query.call_count,1)
                path.write_bytes(b"new package")
                self.assertTrue(StrategyExecutor._verify_signature(path,normalized,"fixture")[0])
                self.assertEqual(query.call_count,2)

    def test_failure_confirmation_keeps_user_choice_and_no_network_on_ui(self):
        from modules.main_pages import update_signature_preflight as ui
        config={"verify_signature":True,sig.RESULT_KEY:(False,"failed")}
        dialog=SimpleNamespace(exec=lambda:ui.ConfirmDialog.Accepted)
        with patch.object(ui,"create_themed_confirm_dialog",return_value=dialog),patch.object(sig,"inspect_signature",side_effect=AssertionError("UI must not run PowerShell")):
            self.assertEqual(ui.confirm_update_signature("package.exe",config,"fixture",None,""),(True,True))
        self.assertFalse(config["verify_signature"])


class LazyUpdateTests(unittest.TestCase):
    """确认页面按需加载安装器，且保留后台任务的结果和清理。"""

    def test_page_import_leaves_installer_unloaded(self):
        import sys
        result = subprocess.run(
            [sys.executable, "-c", (
                "import sys; import modules.main_pages.software_update_page; "
                "assert 'modules.update_services.strategy_executor' not in sys.modules; "
                "assert 'modules.update_services.archive_extractor' not in sys.modules; "
                "assert 'py7zr' not in sys.modules"
            )], capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_worker_preserves_finish_and_cleanup(self):
        from contextlib import ExitStack
        from modules.main_pages import update_worker as worker_module
        from modules.update_services.strategy_executor import StrategyExecutor
        manager = SimpleNamespace(normalize_update_config=lambda value: dict(value))
        row = {"id": "fixture", "node": {"name": "fixture"}, "package_path": "package.zip"}
        for outcome in ((True, "ok"), (False, "rejected"), RuntimeError("fixture failure")):
            with self.subTest(outcome=outcome), ExitStack() as stack:
                stack.enter_context(patch("modules.error_log_bridge.connect_update_errors"))
                for name in ("create_update_log", "write_update_log", "cleanup_update_workspace"):
                    stack.enter_context(patch.object(worker_module, name, return_value=None))
                release = stack.enter_context(patch.object(worker_module, "release_update_workspace"))
                execute = stack.enter_context(patch.object(
                    StrategyExecutor, "execute", **(
                        {"side_effect": outcome} if isinstance(outcome, Exception)
                        else {"return_value": outcome}
                    )
                ))
                stack.enter_context(patch("logging.Logger.exception"))
                worker = worker_module.UpdateWorker(row, manager)
                results = []
                worker.finished.connect(lambda *args: results.append(args))
                worker.run()
                execute.assert_called_once()
                release.assert_called_once()
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0][0], "fixture")
                self.assertEqual(results[0][1], outcome[0] if isinstance(outcome, tuple) else False)

if __name__=="__main__":unittest.main()
