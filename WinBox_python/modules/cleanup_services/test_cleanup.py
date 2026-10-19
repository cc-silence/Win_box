"""系统清理定向回归；全部扫描和删除都限定在测试新建的临时目录。"""
import ctypes
import dataclasses
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
import sys
import traceback
from unittest.mock import patch, MagicMock
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QIcon
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QStackedWidget, QDialog, QHBoxLayout
from modules import resources_rc
from modules.cleanup_services.catalog import SPECS, FileRule, load_rules
from modules.cleanup_services.engine import CleanupEngine, Cancelled, expand_roots
from modules.cleanup_services.controller import CleanupController
from modules.platform_services.cleanup_file_ops import delete_unchanged
from modules.config_manager import BASE_DIR
from modules.main_pages.system_cleanup_page import SystemCleanupPage
from modules.ui_scale_manager import UiScaleManager

def setUpModule():
    global APP, QT_ERRORS, OLD_EXCEPTION_HOOK
    QT_ERRORS = []
    OLD_EXCEPTION_HOOK = sys.excepthook
    sys.excepthook = lambda *args: QT_ERRORS.append("".join(traceback.format_exception(*args)))
    APP = QApplication.instance() or QApplication([])
    UiScaleManager().apply_application_font(APP)

def tearDownModule():
    sys.excepthook = OLD_EXCEPTION_HOOK
    if QT_ERRORS:
        raise AssertionError("Qt callback exceptions: " + repr(QT_ERRORS))

def mock_prompt(choice, parent):
    dialog = QDialog(parent)
    dialog.button_layout = QHBoxLayout(dialog)
    dialog.exec = MagicMock(return_value=choice)
    return dialog

def wait_until(predicate, seconds=4):
    deadline = time.monotonic()+seconds
    while not predicate() and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(0.01)
    if not predicate():
        raise AssertionError("Background task did not settle")
    APP.processEvents()

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="winbox-cleanup-test-")
        self.root = Path(self.temp.name)
        self.cache = self.root/"cache"
        self.cache.mkdir()
        self.spec = dataclasses.replace(SPECS[0], age_days=0)
        self.rules = {self.spec.key: (FileRule("%Temp%", ("*.tmp",), True),)}
        self.engine = CleanupEngine(self.rules, {"Temp": str(self.cache)}, (self.cache/"protected",))
        self.cancel = threading.Event()
        self.context = patch("modules.cleanup_services.engine.SPECS", (self.spec,))
        self.context.start()

    def tearDown(self):
        self.context.stop()
        self.engine.close()
        self.temp.cleanup()

    def write(self, relative, content=b"garbage"):
        path = self.cache/relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_catalog_integrity_and_reviewed_keys(self):
        rules = load_rules(BASE_DIR/"bin/cleanup")
        self.assertEqual(len(rules), 34)
        self.assertEqual(sum(map(len, rules.values())), 56)
        self.assertNotIn("cert9.db", repr(rules))
        self.assertNotIn("Service Worker", repr(rules))
        bad = self.root/"rules"
        bad.mkdir()
        (bad/"Winapp2.ini").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            load_rules(bad)

    def test_scan_deduplicates_and_clean_only_selected_unchanged_files(self):
        a = self.write("old.tmp", b"1234567")
        personal = self.write("document.txt", b"personal")
        protected = self.write("protected/keep.tmp", b"protected")
        self.rules[self.spec.key] = self.rules[self.spec.key]*2
        self.assertTrue(a.exists())
        stats = self.engine.scan(self.cancel, lambda _: None)
        self.assertEqual(stats[self.spec.key]["count"], 1)
        self.assertEqual(stats[self.spec.key]["size"], 7)
        new = self.write("created-after-scan.tmp", b"new")
        result = self.engine.clean((self.spec.key,), self.cancel, lambda _: None)
        self.assertEqual((result["count"], result["size"]), (1, 7))
        self.assertFalse(a.exists())
        for path in (personal, protected, new):
            self.assertTrue(path.exists())

    def test_all_thirteen_categories_with_real_catalog_and_fake_environment(self):
        rules = load_rules(BASE_DIR/"bin/cleanup")
        paths = {
            "user_temp": "temp/old.tmp", "system_temp": "windows/Temp/old.tmp",
            "reports": "programdata/Microsoft/Windows/WER/ReportArchive/old/report.wer",
            "dumps": "local/CrashDumps/old.dmp",
            "chrome": "local/Google/Chrome Beta/User Data/Default/Cache/data/cache.bin",
            "edge": "local/Microsoft/Edge/User Data/Default/Cache/cache.bin",
            "firefox": "local/Mozilla/Firefox/Profiles/test/cache2/entries/cache.bin",
            "brave": "local/BraveSoftware/Brave-Browser/User Data/Default/Cache/cache.bin",
            "vivaldi": "local/Vivaldi/User Data/Default/Cache/cache.bin",
            "opera": "roaming/Opera Software/Opera Stable/Default/Cache/cache.bin",
            "directx": "local/D3DSCache/cache.bin", "nvidia": "local/NVIDIA/DXCache/cache.bin",
            "intel": "home/AppData/LocalLow/Intel/ShaderCache/cache.bin",
        }
        created = []
        for key, path in paths.items():
            p = self.root/path; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(key.encode())
            created.append(p)
        login = self.root/"local/Google/Chrome Beta/User Data/Default/Login Data"
        login.write_bytes(b"password database")
        variables = {"Temp": self.root/"temp", "WinDir": self.root/"windows",
                     "ProgramData": self.root/"programdata", "LocalAppData": self.root/"local",
                     "AppData": self.root/"roaming", "UserProfile": self.root/"home"}
        engine = CleanupEngine(rules, variables)
        try:
            with patch("modules.cleanup_services.engine.SPECS", SPECS), patch("modules.cleanup_services.engine.time.time_ns", return_value=time.time_ns()+8*86400*10**9):
                stats = engine.scan(threading.Event(), lambda _: None)
            for key in paths:
                self.assertGreater(stats[key]["count"], 0, (key, stats[key]))
            with patch("modules.cleanup_services.engine.SPECS", SPECS):
                result = engine.clean(tuple(paths), threading.Event(), lambda _: None)
            self.assertEqual(result["count"], len(created))
            self.assertEqual(result["skipped"], 0)
            self.assertTrue(login.exists())
            self.assertTrue(all(not p.exists() for p in created))
        finally:
            engine.close()

    def test_changed_and_locked_files_are_skipped(self):
        changed = self.write("changed.tmp")
        locked = self.write("locked.tmp")
        stats = self.engine.scan(self.cancel, lambda _: None)
        self.assertEqual(stats[self.spec.key]["count"], 2)
        changed.write_bytes(b"modified after scan")
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
        k.CreateFileW.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k.CreateFileW(str(locked), 0x80000000, 1, None, 3, 0, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            result = self.engine.clean((self.spec.key,), self.cancel, lambda _: None)
        finally:
            k.CloseHandle(handle)
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["skipped"], 2)
        self.assertTrue(changed.exists() and locked.exists())

    def test_recent_files_kept_and_cancelled_scan_not_cleanable(self):
        p = self.write("recent.tmp")
        with patch("modules.cleanup_services.engine.SPECS", (dataclasses.replace(self.spec, age_days=7),)):
            stats = self.engine.scan(self.cancel, lambda _: None)
        self.assertEqual(stats[self.spec.key]["count"], 0)
        self.assertGreater(stats[self.spec.key]["excluded"], 0)
        self.cancel.set()
        with self.assertRaises(Cancelled):
            self.engine.scan(self.cancel, lambda _: None)
        self.assertFalse(self.engine.complete)
        with self.assertRaises(ValueError):
            self.engine.clean((self.spec.key,), threading.Event(), lambda _: None)
        self.assertTrue(p.exists())

    def test_clean_cancel_preserves_remaining_and_reports_actual_count(self):
        paths = [self.write(str(i)+".tmp") for i in range(30)]
        self.engine.scan(self.cancel, lambda _: None)
        def progress(_):
            self.cancel.set()
        with self.assertRaises(Cancelled):
            self.engine.clean((self.spec.key,), self.cancel, progress)
        summary = self.engine.last_result
        deleted = sum(not p.exists() for p in paths)
        self.assertGreater(deleted, 0)
        self.assertLess(deleted, 30)
        self.assertEqual(summary["count"], deleted)
        self.assertEqual(summary["size"], deleted*7)

    def test_hardlinks_and_directory_junction_escape_are_rejected(self):
        outside = self.root/"outside"
        outside.mkdir()
        target = outside/"keep.tmp"
        target.write_bytes(b"keep")
        hard = self.cache/"hard.tmp"
        os.link(target, hard)
        junction = self.cache/"junction"
        result = subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(junction), str(outside)],
                                capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0)
        try:
            stats = self.engine.scan(self.cancel, lambda _: None)
            self.assertEqual(stats[self.spec.key]["count"], 0)
            self.assertTrue(target.exists())
            with self.assertRaises(ValueError):
                list(expand_roots("%Missing%/cache", {}, self.cancel, time.monotonic()+1))
            original = self.write("original.tmp", b"same")
            self.engine.scan(self.cancel, lambda _: None)
            original.unlink()
            os.link(target, original)
            result = self.engine.clean((self.spec.key,), self.cancel, lambda _: None)
            self.assertEqual(result["count"], 0)
            self.assertTrue(target.exists())
        finally:
            junction.rmdir()

    def test_browser_running_prevents_scan_and_newly_started_browser_prevents_clean(self):
        p = self.write("browser.tmp")
        spec = dataclasses.replace(self.spec, processes=("test-browser.exe",))
        running = [True]
        self.engine.process_check = lambda names: running[0]
        with patch("modules.cleanup_services.engine.SPECS", (spec,)):
            stats = self.engine.scan(self.cancel, lambda _: None)
            self.assertEqual(stats[self.spec.key]["count"], 0)
            running[0] = False
            stats = self.engine.scan(self.cancel, lambda _: None)
            self.assertEqual(stats[self.spec.key]["count"], 1)
            running[0] = True
            result = self.engine.clean((self.spec.key,), self.cancel, lambda _: None)
        self.assertEqual(result["skipped"], 1)
        self.assertTrue(p.exists())

class ControllerAndPageTests(unittest.TestCase):
    def test_controller_duplicate_click_cancel_and_dispose(self):
        started = threading.Event()
        class FakeEngine:
            complete = False
            def scan(self, cancel, report):
                started.set()
                cancel.wait(2)
                raise Cancelled()
            def close(self):
                self.closed = True
        engine = FakeEngine()
        c = CleanupController(engine_factory=lambda: engine)
        outcomes = []
        c.finished.connect(outcomes.append)
        self.assertTrue(c.scan())
        self.assertFalse(c.scan())
        wait_until(started.is_set)
        self.assertTrue(c.active)
        c.cancel()
        wait_until(lambda: not c.active)
        self.assertTrue(outcomes[0]["cancelled"])
        c.dispose()
        self.assertTrue(engine.closed)

    def test_page_themes_scale_and_manual_selection(self):
        p = SystemCleanupPage()
        self.assertFalse(p.controller.active)
        self.assertFalse(p.clean_button.isEnabled())
        p._progress(dict(stage="scan", completed=13, total=13, title="test",
                         item=dict(key=SPECS[0].key, count=2, size=4096, state="ready", errors=0)))
        p.mode = "scan"
        p._finished(dict(ok=True, value=p.stats))
        self.assertTrue(p.clean_button.isEnabled())
        p.select_all(False)
        self.assertFalse(p.clean_button.isEnabled())
        p.table.items[SPECS[0].key].setCheckState(0,Qt.Checked)
        self.assertTrue(p.clean_button.isEnabled())
        for theme in (False, True):
            for scale in UiScaleManager.GLOBAL_LEVELS:
                p.scale_manager = UiScaleManager(scale)
                p.set_light_theme(theme, force=True)
                p.apply_scale()
                p.resize(1600, 1000)
                p.show()
                APP.processEvents()
                self.assertGreater(p.scan_button.height(), 0)
                self.assertTrue(p.table.rootIsDecorated())
                self.assertEqual(p.bar.height(), p.scale_manager.px(6))
                for row, spec in enumerate(SPECS):
                    if spec.kind == "system":
                        self.assertTrue(p.table.items[spec.key].flags() & Qt.ItemIsUserCheckable)
        p.controller.dispose()
        p.close()
        p.deleteLater()


    def test_page_real_controller_scan_confirm_clean(self):
        with tempfile.TemporaryDirectory(prefix="winbox-cleanup-page-test-") as directory:
            root = Path(directory)
            cache = root/"cache"
            cache.mkdir()
            target = cache/"old.tmp"
            target.write_bytes(b"garbage")
            spec = dataclasses.replace(SPECS[0], age_days=0)
            rules = {spec.key: (FileRule("%Temp%", ("*.tmp",), True),)}
            controller = CleanupController(engine_factory=lambda: CleanupEngine(rules, {"Temp": cache}))
            page = SystemCleanupPage(controller=controller)
            try:
                with patch("modules.cleanup_services.engine.SPECS", (spec,)), patch("modules.platform_services.process_service.list_processes_by_names", return_value=[]):
                    page.start_scan()
                    self.assertFalse(page.scan_button.isEnabled())
                    wait_until(lambda: not controller.active)
                    self.assertTrue(page.scanned)
                    self.assertTrue(page.clean_button.isEnabled())
                    with patch("modules.main_pages.system_cleanup_page.ConfirmDialog") as dialog:
                        dialog.return_value.exec.return_value = 1
                        page.request_clean()
                        wait_until(lambda: not controller.active)
                    self.assertFalse(target.exists())
                    self.assertIn("7 B", page.summary.text())
                    self.assertFalse(page.clean_button.isEnabled())
                    self.assertTrue(page.scan_button.isEnabled())
            finally:
                controller.dispose()
                page.close()
                page.deleteLater()

    def test_navigation_lazy_creation_and_release(self):
        from modules.desktop_shell.cleanup_feature import CleanupFeature
        window = QMainWindow()
        root = QWidget(window)
        window.setCentralWidget(root)
        top = QWidget(root)
        nav = QVBoxLayout(top)
        stack = QStackedWidget(root)
        blank = QWidget(stack)
        stack.addWidget(blank)
        window.ui = SimpleNamespace(topMenu=top, verticalLayout_8=nav, pagesContainer=stack, stackedWidget=stack)
        window._sidebar_icon_specs = {}
        window.scale_manager = UiScaleManager()
        window.current_theme_name = "light.qss"
        window.settings_page = None
        window.runtime = None
        window._settings_return_page = None
        window._prepare_page_switch = MagicMock()
        window._update_sidebar_selection = MagicMock()
        feature = CleanupFeature(window)
        self.assertIsNone(feature.page)
        icon_path, icon_size = window._sidebar_icon_specs["btn_system_cleanup"]
        from modules.icon_utils import get_theme_icon
        for light in (False, True):
            self.assertFalse(get_theme_icon(icon_path, light).pixmap(icon_size, icon_size).isNull())
        with patch("modules.ui_functions.UIFunctions.fade_switch_stack", side_effect=lambda s,p:s.setCurrentWidget(p)):
            feature.open()
        self.assertFalse(feature.active)
        self.assertFalse(feature.can_release())
        stack.setCurrentWidget(blank)
        self.assertTrue(feature.can_release())
        started = threading.Event()
        class BusyEngine:
            complete = False
            def scan(self, cancel, report):
                started.set()
                cancel.wait(2)
                raise Cancelled()
            def close(self):
                pass
        feature.page.controller._factory = BusyEngine
        with patch("modules.platform_services.process_service.list_processes_by_names", return_value=[]):
            feature.page.start_scan()
            wait_until(started.is_set)
        self.assertFalse(feature.can_release())
        callbacks = []
        feature.shutdown(lambda: callbacks.append(True))
        wait_until(lambda: not feature.active)
        self.assertEqual(callbacks, [True])
        self.assertTrue(feature.can_release())
        feature.release()
        self.assertIsNone(feature.page)
        window.close()
        window.deleteLater()


class ExpandedCleanupTests(unittest.TestCase):
    def test_extra_caches_preserve_settings_extensions_and_tool_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            paths=["local/pip/http-v2/data", "local/npm-cache/_cacache/data", "roaming/Code/Cache/data",
                   "roaming/Code/CachedData/data", "roaming/Code/CachedExtensionVSIXs/data"]
            keep=["roaming/Code/User/settings.json", "home/.vscode/extensions/extension",
                  "home/.codex/sessions/session", "home/.local/bin/tool", "local/uv/python/python.exe",
                  "local/npm-cache/_npx/installed-tool"]
            for name in paths+keep:
                p=root/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b"keep or cache")
            rules=load_rules(BASE_DIR/"bin/cleanup")
            specs=tuple(s for s in SPECS if s.key in ("pip","npm","vscode"))
            engine=CleanupEngine(rules,{"LocalAppData":root/"local","AppData":root/"roaming"})
            try:
                with patch("modules.cleanup_services.engine.SPECS",specs):
                    stats=engine.scan(threading.Event(),lambda _:None)
                    self.assertEqual(sum(x["count"] for x in stats.values()),5)
                    result=engine.clean(tuple(s.key for s in specs),threading.Event(),lambda _:None)
                self.assertEqual(result["count"],5)
                self.assertTrue(all(not (root/p).exists() for p in paths))
                self.assertTrue(all((root/p).exists() for p in keep))
            finally:engine.close()

    def test_selected_running_software_prompts_and_reject_stops_scan(self):
        created=[]
        class FakeEngine:
            complete=False
            def scan(self,cancel,report):
                created.append(True)
                return {}
            def close(self):pass
        controller=CleanupController(engine_factory=FakeEngine)
        page=SystemCleanupPage(controller=controller)
        try:
            with patch("modules.platform_services.process_service.list_processes_by_names",return_value=[{"name":"Code.exe","pid":"1"}]), patch("modules.main_pages.system_cleanup_page.ConfirmDialog") as dialog:
                dialog.return_value=mock_prompt(0,page)
                page.start_scan()
                wait_until(lambda:not controller.active)
                dialog.assert_called_once()
                self.assertIn("VS Code",dialog.call_args.args[1])
                self.assertFalse(created)
            code_row=next(i for i,s in enumerate(SPECS) if s.key=="vscode")
            page.table.items["vscode"].setCheckState(0,Qt.Unchecked)
            with patch("modules.platform_services.process_service.list_processes_by_names",return_value=[{"name":"Code.exe","pid":"1"}]), patch("modules.main_pages.system_cleanup_page.ConfirmDialog") as dialog:
                page.start_scan()
                wait_until(lambda:not controller.active)
                dialog.assert_not_called()
                self.assertTrue(created)
        finally:
            controller.dispose();page.close();page.deleteLater()

    def test_recycle_uses_adapter_and_system_items_can_select(self):
        spec=next(s for s in SPECS if s.key=="recycle")
        adapter=MagicMock()
        adapter.scan.return_value=dict(count=3,size=90,state="ready")
        adapter.clean.return_value=dict(count=3,size=90)
        engine=CleanupEngine({"recycle":()}, {},system=adapter)
        try:
            with patch("modules.cleanup_services.engine.SPECS",(spec,)):
                engine.scan(threading.Event(),lambda _:None)
                result=engine.clean(("recycle",),threading.Event(),lambda _:None)
            self.assertEqual((result["count"],result["size"]),(3,90))
            adapter.clean.assert_called_once()
        finally:engine.close()
        page=SystemCleanupPage()
        try:
            page.select_all(True)
            for row,s in enumerate(SPECS):
                if s.kind=="system":
                    self.assertTrue(page.table.items[s.key].flags() & Qt.ItemIsUserCheckable)
                    self.assertEqual(page.table.items[s.key].checkState(0),Qt.Checked)
        finally:page.controller.dispose();page.deleteLater()

    def test_recycle_changed_totals_refused_and_uv_uses_own_cli(self):
        from modules.platform_services import cleanup_system as system
        with patch.object(system,"recycle_snapshot",return_value={"count":2,"size":20}), patch.object(system,"_shell") as shell:
            with self.assertRaises(ValueError):
                system.empty_recycle({"count":1,"size":10})
            shell.assert_not_called()
        with patch.object(system,"_uv_run",return_value="pruned") as run:
            self.assertEqual(system.prune_uv(threading.Event()),"pruned")
            self.assertEqual(run.call_args.args[0],["cache","prune"])
        with patch.object(system,"_uv_run",return_value="//server/cache"):
            with self.assertRaises(ValueError):system.uv_cache_path(threading.Event())


    def test_uv_path_rejects_custom_and_protected_directories(self):
        from modules.cleanup_services.system_adapter import SystemCleanupAdapter
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            adapter=SystemCleanupAdapter()
            engine=SimpleNamespace(variables={"LocalAppData":str(root)},protected=())
            adapter._check_uv_root(root/"uv/cache",engine)
            with self.assertRaises(ValueError):
                adapter._check_uv_root(root/".codex",engine)
            engine.protected=(str(root/"uv"),)
            with self.assertRaises(ValueError):
                adapter._check_uv_root(root/"uv/cache",engine)


class BrowserCloseFlowTests(unittest.TestCase):
    def test_force_skip_cancel_and_repeated_clicks(self):
        for choice in (0,1,2):
            with self.subTest(choice=choice):
                scans=[]
                class FakeEngine:
                    complete=False
                    def scan(self,cancel,report):
                        scans.append(True)
                        return {}
                    def close(self):pass
                controller=CleanupController(engine_factory=FakeEngine)
                page=SystemCleanupPage(controller=controller)
                try:
                    with patch("modules.platform_services.process_service.list_processes_by_names",return_value=[{"name":"msedge.exe","pid":"10"}]), patch("modules.main_pages.system_cleanup_page.ConfirmDialog") as dialog, patch("modules.platform_services.cleanup_processes.stop_confirmed_software",return_value=dict(remaining=[],failures=[])) as stop:
                        dialog.return_value=mock_prompt(choice,page)
                        page.start_scan()
                        page.start_scan()
                        wait_until(lambda:not controller.active)
                        self.assertEqual(len(scans),0 if choice==0 else 1)
                        self.assertEqual(stop.call_count,1 if choice==1 else 0)
                        self.assertEqual(dialog.call_count,1)
                        if choice==1:self.assertEqual(stop.call_args.args[0],{"msedge.exe"})
                finally:
                    controller.dispose();page.close();page.deleteLater()

    def test_controller_rejects_unchecked_or_unconfirmed_software(self):
        controller=CleanupController()
        with patch("modules.platform_services.cleanup_processes.stop_confirmed_software") as stop:
            self.assertFalse(controller.force_stop(["edge"]))
            controller.running_keys={"firefox"}
            self.assertFalse(controller.force_stop(["edge"]))
            stop.assert_not_called()
        controller.dispose()

    def test_scan_late_process_prompts_once_and_skips_without_loop(self):
        scans=[]
        edge=next(s for s in SPECS if s.key=="edge")
        class FakeEngine:
            complete=True
            def scan(self,cancel,report):
                scans.append(True)
                item=dict(key="edge",count=0,size=0,errors=0,blocked=True,state="blocked")
                report(dict(stage="scan",completed=1,total=1,title="edge",item=item))
                return {"edge":item}
            def close(self):pass
        c=CleanupController(engine_factory=FakeEngine)
        page=SystemCleanupPage(controller=c)
        try:
            with patch("modules.platform_services.process_service.list_processes_by_names",side_effect=[[],[{"name":"msedge.exe","pid":"10"}]]), patch("modules.main_pages.system_cleanup_page.ConfirmDialog") as dialog, patch("modules.platform_services.cleanup_processes.stop_confirmed_software") as stop:
                dialog.return_value=mock_prompt(2,page)
                page.start_scan()
                wait_until(lambda:not c.active)
                self.assertEqual(len(scans),2)
                self.assertEqual(dialog.call_count,1)
                stop.assert_not_called()
                row=SPECS.index(edge)
                self.assertNotEqual(page.table.items[edge.key].text(1),"0")
        finally:c.dispose();page.close();page.deleteLater()

    def test_clean_click_rechecks_background_before_confirmation(self):
        c=CleanupController()
        page=SystemCleanupPage(controller=c)
        edge=next(s for s in SPECS if s.key=="edge")
        page.stats={"edge":dict(count=1,size=10)}
        page.scanned=True
        try:
            with patch("modules.platform_services.process_service.list_processes_by_names",return_value=[{"name":"msedge.exe","pid":"10"}]), patch("modules.main_pages.system_cleanup_page.ConfirmDialog") as dialog, patch("modules.platform_services.cleanup_processes.stop_confirmed_software") as stop:
                dialog.return_value=mock_prompt(0,page)
                page.request_clean()
                wait_until(lambda:not c.active)
                self.assertEqual(dialog.call_count,1)
                self.assertEqual(c.running_keys,{"edge"})
                stop.assert_not_called()
        finally:c.dispose();page.close();page.deleteLater()

    def test_verified_process_mismatch_and_cancellation_do_not_terminate(self):
        from modules.platform_services import cleanup_processes as process
        api=MagicMock()
        api.ProcessIdToSessionId.return_value=1
        api.OpenProcess.return_value=123
        def running(handle,code):
            code._obj.value=259
            return 1
        api.GetExitCodeProcess.side_effect=running
        def wrong_image(handle,flags,buffer,length):
            buffer.value="C:/unrelated/other.exe"
            return 1
        api.QueryFullProcessImageNameW.side_effect=wrong_image
        with patch.object(process,"_api",return_value=api):
            with self.assertRaises(ValueError):process._terminate_verified(10,"msedge.exe",100)
        api.TerminateProcess.assert_not_called()
        api.CloseHandle.assert_called_once_with(123)
        cancel=threading.Event();cancel.set()
        with patch.object(process,"list_processes_by_names",return_value=[dict(name="msedge.exe",pid="10")]), patch.object(process,"_terminate_verified") as terminate:
            with self.assertRaises(InterruptedError):process.stop_confirmed_software({"msedge.exe"},cancel)
            terminate.assert_not_called()
        with self.assertRaises(ValueError):
            process.stop_confirmed_software({"python.exe"},threading.Event())

    def test_portable_firefox_only_rebuildable_caches(self):
        from modules.platform_services.cleanup_browser_paths import portable_firefox_cache_paths
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"firefox").mkdir();(root/"firefox/firefox.exe").write_bytes(b"fixture")
            profile=root/"config/profiles/example"
            caches=[profile/name/"file" for name in ("cache2","startupCache","shader-cache","thumbnails")]
            keep=[profile/"logins.json",profile/"key4.db",profile/"places.sqlite",profile/"storage/default/site/cache/offline-data"]
            for p in caches+keep:p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"data")
            rules={"firefox":tuple(FileRule(path,("*",),True) for path in portable_firefox_cache_paths((root,)))}
            spec=next(s for s in SPECS if s.key=="firefox")
            engine=CleanupEngine(rules,{})
            try:
                with patch("modules.cleanup_services.engine.SPECS",(spec,)):
                    stats=engine.scan(threading.Event(),lambda _:None)
                    self.assertEqual(stats["firefox"]["count"],4)
                    result=engine.clean(("firefox",),threading.Event(),lambda _:None)
                self.assertEqual(result["count"],4)
                self.assertTrue(all(p.exists() for p in keep))
            finally:engine.close()

if __name__ == "__main__":
    unittest.main(verbosity=2)
