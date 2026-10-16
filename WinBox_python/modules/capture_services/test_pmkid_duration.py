"""无限时采集、连接续期、手动停止收尾和配置隔离回归。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import subprocess
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from . import test_result_policy as fixtures
from .openwrt import process_lease
from .openwrt.remote_process import RemoteProcessManager
from .openwrt.pmkid_capture import PmkidCaptureUpdate


class UnlimitedCaptureTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.PmkidWaitTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def capture(self,stop_at=1100,shutdown=None):
        f=self.f
        def sleep(seconds):
            f.now+=seconds
            if f.now>=stop_at:f.event.set()
        updates=[]
        with patch(fixtures.PMKID+".time",NS(monotonic=lambda:f.now,sleep=sleep)):
            result=f.capture.capture(f.workspace,"mock","s",0,(),f.manager,f.event,
                                     updates.append,idle_timeout=0,
                                     finalization_cancel_event=shutdown)
        return result,updates

    def test_unlimited_passes_180_and_600_until_manual_stop(self):
        result,updates=self.capture()
        self.assertEqual(self.f.now,1100)
        self.assertTrue(result.cancelled)
        self.assertGreater(self.f.process.renew_watchdog.call_count,15)
        options=self.f.process.start.call_args.kwargs
        self.assertEqual(options["max_runtime"],0)
        self.assertIn("renewable_output",options)
        self.assertTrue(all(value.total==0 for value in updates))
        self.assertTrue(any(value.note for value in updates))
        self.assertTrue(any(value.captured_bytes is not None for value in updates))
        final_event=self.f.manager.download_atomic.call_args.args[2]
        self.assertIsNot(final_event,self.f.event)
        self.assertFalse(final_event.is_set())
        self.f.process.stop.assert_called_once()

    def test_software_exit_cancels_final_download(self):
        shutdown=Event();shutdown.set()
        with self.assertRaises(RuntimeError):
            self.capture(stop_at=5,shutdown=shutdown)
        self.f.manager.download_atomic.assert_not_called()
        self.f.process.stop.assert_called_once()

    def test_selected_targets_complete_after_old_limit(self):
        f=self.f
        plan=replace(f.capture.prepare.return_value,targets=("02:00:00:00:00:01",))
        f.capture.prepare.return_value=plan
        f.capture._all_filtered_done.side_effect=lambda *a,**k:f.now>=660
        result=f.capture.capture(f.workspace,"mock","s",0,plan.targets,f.manager,
                                 f.event,idle_timeout=0)
        self.assertEqual(f.now,660)
        self.assertFalse(result.cancelled)
        self.assertTrue(result.finished_early)

    def test_independent_idle_rule_remains_effective(self):
        f=self.f
        result=f.capture.capture(f.workspace,"mock","s",0,(),f.manager,f.event,
                                 idle_timeout=30)
        self.assertEqual(f.now,45)
        self.assertTrue(result.finished_early)
        self.assertFalse(result.cancelled)

    def test_resource_limit_and_renewal_failure_stop_without_false_success(self):
        f=self.f
        f.capture._remote_file_size=Mock(return_value=process_lease.MAX_CAPTURE_BYTES+1)
        with self.assertRaises(RuntimeError):self.capture()
        f.manager.download_atomic.assert_not_called()

    def test_renewal_error_runs_normal_stop(self):
        self.f.process.renew_watchdog.side_effect=RuntimeError("renewal failed")
        with self.assertRaisesRegex(RuntimeError,"renewal failed"):self.capture()
        self.f.process.stop.assert_called_once()
        self.f.manager.download_atomic.assert_not_called()


class LeaseTests(unittest.TestCase):
    def manager(self):
        runner=Mock()
        runner.run.return_value=NS(exit_code=0,timed_out=False,cancelled=False,stdout="123 456",stderr="")
        runner.ssh_client._client=object()
        manager=RemoteProcessManager(runner)
        manager.supervise=Mock(return_value=False)
        return manager,runner

    def test_lease_is_not_a_fixed_runtime_and_is_atomic(self):
        manager,runner=self.manager()
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        command=runner.run.call_args.args[1]
        self.assertNotIn("sleep 600",command)
        self.assertIn("/proc/uptime",command)
        self.assertIn("WINBOX_WATCHDOG_SIZE_LIMIT",command)
        manager.renew_watchdog(handle)
        renewal=runner.run.call_args.args[1]
        self.assertIn("mv -f",renewal)
        self.assertIn("123",renewal)
        manager.forget("owned")
        self.assertFalse(manager._leases)

    def test_new_connection_or_unregistered_handle_never_renews(self):
        manager,runner=self.manager()
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        count=runner.run.call_count
        runner.ssh_client._client=object()
        with self.assertRaises(RuntimeError):manager.renew_watchdog(handle)
        self.assertEqual(runner.run.call_count,count)

    def test_renew_failure_reports_branch_exit_code(self):
        manager,runner=self.manager()
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        runner.run.return_value=NS(exit_code=11,timed_out=False,cancelled=False,
                                   stdout="",stderr="")
        with self.assertRaisesRegex(RuntimeError,"退出码 11：租约文件缺失或不是普通文件"):
            manager.renew_watchdog(handle)

    def test_renew_transport_failure_keeps_stderr_tail(self):
        manager,runner=self.manager()
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        runner.run.return_value=NS(exit_code=-1,timed_out=False,cancelled=False,
                                   stdout="",stderr="SSHException: Channel closed.")
        with self.assertRaisesRegex(RuntimeError,"退出码 -1：本地与远端传输异常.*Channel closed"):
            manager.renew_watchdog(handle)

    @staticmethod
    def _scripted_manager(handler):
        """按命令名返回不同结果的替身，便于验证续期前后的清理与重试。"""
        runner=Mock()
        runner.run.side_effect=lambda name,command,**kwargs:handler(name,command)
        runner.ssh_client._client=object()
        manager=RemoteProcessManager(runner)
        manager.supervise=Mock(return_value=False)
        return manager,runner

    @staticmethod
    def _start_result():
        return NS(exit_code=0,timed_out=False,cancelled=False,stdout="123 456",stderr="")

    def test_renew_ensures_tmp_space_before_writing(self):
        calls=[]
        def handler(name,command):
            calls.append(name)
            if name.startswith("start_"):
                return self._start_result()
            if name=="check_remote_tmp":
                return NS(exit_code=0,timed_out=False,cancelled=False,stdout="4",stderr="")
            return NS(exit_code=0,timed_out=False,cancelled=False,stdout="reaped=1",stderr="")
        manager,_=self._scripted_manager(handler)
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        with self.assertRaisesRegex(RuntimeError,"仅剩约 4 MB"):
            manager.renew_watchdog(handle)
        self.assertIn("reap_stale_processes",calls)
        self.assertIn("recycle_residual_dirs",calls)
        self.assertNotIn("renew_capture_watchdog",calls)

    def test_renew_temp_write_failure_cleans_and_retries(self):
        calls=[]
        def handler(name,command):
            calls.append(name)
            if name.startswith("start_"):
                return self._start_result()
            if name=="check_remote_tmp":
                return NS(exit_code=0,timed_out=False,cancelled=False,stdout="123 456",stderr="")
            if name=="renew_capture_watchdog" and calls.count("renew_capture_watchdog")==1:
                return NS(exit_code=13,timed_out=False,cancelled=False,stdout="",stderr="")
            return NS(exit_code=0,timed_out=False,cancelled=False,stdout="reaped=1",stderr="")
        manager,_=self._scripted_manager(handler)
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        manager.renew_watchdog(handle)
        self.assertEqual(calls.count("renew_capture_watchdog"),2)
        self.assertIn("reap_stale_processes",calls)

    def test_renew_temp_write_failure_reports_reason_and_tmp_free(self):
        calls=[]
        def handler(name,command):
            calls.append(name)
            if name.startswith("start_"):
                return self._start_result()
            if name=="check_remote_tmp":
                # 续期前空间够，写临时文件失败后 /tmp 已被写满。
                return NS(exit_code=0,timed_out=False,cancelled=False,
                          stdout="3" if calls.count("check_remote_tmp")>1 else "123 456",stderr="")
            if name=="renew_capture_watchdog":
                return NS(exit_code=13,timed_out=False,cancelled=False,
                          stdout="cannot create /tmp/owned/x: No space left on device",stderr="")
            return NS(exit_code=0,timed_out=False,cancelled=False,stdout="reaped=0",stderr="")
        manager,_=self._scripted_manager(handler)
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        with self.assertRaisesRegex(RuntimeError,
                "退出码 13：租约临时文件写入失败.*No space left on device.*剩余约 3 MB"):
            manager.renew_watchdog(handle)

    def test_stop_retries_once_and_recovers(self):
        attempts=[]
        def handler(name,command):
            attempts.append(name)
            if name.startswith("start_"):
                return self._start_result()
            if name=="stop_hcxdumptool" and attempts.count("stop_hcxdumptool")==1:
                return NS(exit_code=1,timed_out=False,cancelled=False,stdout="",stderr="Channel closed.")
            return NS(exit_code=0,timed_out=False,cancelled=False,stdout="",stderr="")
        manager,_=self._scripted_manager(handler)
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        manager.stop(handle)
        self.assertEqual(attempts.count("stop_hcxdumptool"),2)
        self.assertEqual(manager.handles(),())

    def test_stop_reports_after_retry_failure(self):
        attempts=[]
        def handler(name,command):
            attempts.append(name)
            if name.startswith("start_"):
                return self._start_result()
            return NS(exit_code=1,timed_out=False,cancelled=False,stdout="",stderr="Channel closed.")
        manager,_=self._scripted_manager(handler)
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        with self.assertRaisesRegex(RuntimeError,"Channel closed"):
            manager.stop(handle)
        self.assertEqual(attempts.count("stop_hcxdumptool"),2)
        self.assertEqual(manager.handles(),(handle,))

    def test_paths_outside_owned_directory_rejected(self):
        for output,log in (("/etc/anything","/tmp/owned/tool.log"),
                           ("/tmp/owned/out","/etc/anything")):
            with self.assertRaises(ValueError):
                process_lease.create_lease_commands("/tmp/owned",log,output)

    def test_emitted_shell_scripts_parse_without_execution(self):
        shell=Path("C:/Program Files/Git/bin/bash.exe")
        if not shell.is_file():self.skipTest("shell syntax checker unavailable")
        manager,runner=self.manager()
        handle=manager.start("hcxdumptool","echo fixture","owned","/tmp/owned",
                             renewable_output="/tmp/owned/pmkid.pcapng")
        startup=runner.run.call_args.args[1]
        manager.renew_watchdog(handle)
        renewal=runner.run.call_args.args[1]
        for command in (startup,renewal):
            result=subprocess.run([str(shell),"--noprofile","--norc","-n"],
                input=command,text=True,capture_output=True,timeout=5,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            self.assertEqual(result.returncode,0,result.stderr)


class DurationSettingsTests(unittest.TestCase):
    def test_old_handshake_timeout_does_not_set_pmkid_duration(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        with tempfile.TemporaryDirectory() as folder:
            manager=CaptureSettingsManager(Path(folder)/"settings.json")
            values=manager.normalize({"openwrt":{"idle_timeout_seconds":180,
                       "pmkid_idle_timeout_seconds":0}})["openwrt"]
            self.assertEqual(values["pmkid_duration_seconds"],0)
            manager.save({"openwrt":{**values,"pmkid_duration_seconds":600}})
            values=manager.load()["openwrt"]
            self.assertEqual(values["pmkid_duration_seconds"],600)
            self.assertEqual(values["pmkid_idle_timeout_seconds"],0)
            self.assertEqual(values["idle_timeout_seconds"],180)


class DurationPageTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.ResultStateTests.setUpClass.__func__)
    setUp=fixtures.ResultStateTests.setUp
    tearDown=fixtures.ResultStateTests.tearDown
    def test_unlimited_page_save_reopen_and_progress(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        from modules.main_pages.packet_capture.openwrt.capture_settings_page import CaptureSettingsPage
        with tempfile.TemporaryDirectory() as folder,patch.object(CaptureSettingsPage,"_refresh_dictionary_count"):
            manager=CaptureSettingsManager(Path(folder)/"settings.json")
            settings=manager.normalize({"openwrt":{"pmkid_duration_seconds":0,
                                      "pmkid_idle_timeout_seconds":0}})["openwrt"]
            page=CaptureSettingsPage(self.service,settings)
            try:
                self.assertEqual(page.pmkid_duration_seconds.value(),0)
                page.pmkid_duration_seconds.setValue(600)
                manager.save({"openwrt":page.collect_settings()})
                self.assertEqual(manager.load()["openwrt"]["pmkid_duration_seconds"],600)
                self.assertEqual(manager.load()["openwrt"]["pmkid_idle_timeout_seconds"],0)
            finally:page.cancel_preview();page.deleteLater()
        self.service.task_controller.begin("pmkid_global","s")
        self.service._on_openwrt_pmkid_progress(PmkidCaptureUpdate(1100,0))
        progress=self.service.openwrt_snapshot.progress
        self.assertTrue(progress.indeterminate)
        self.assertIn("1100",progress.detail)

    def test_progress_messages_are_bounded_and_show_received_bytes(self):
        self.service.task_controller.begin("pmkid_global","progress")
        self.messages.clear()
        for second in range(66):
            self.service._on_openwrt_pmkid_progress(
                PmkidCaptureUpdate(second,0,captured_bytes=1024 if second >= 15 else None))
        self.assertEqual(len(self.messages),3)
        self.assertIn("1.0 KB",self.messages[-1][0])
        self.assertNotIn("已抓到可用包",self.messages[-1][0])
        self.assertTrue(self.service.openwrt_snapshot.progress.indeterminate)

    def test_select_all_skips_hidden_and_empty_under_display_mask(self):
        from modules.main_pages.packet_capture.openwrt.access_point_table import AccessPointTable
        from modules.capture_services.openwrt.models import AccessPointInfo
        table=AccessPointTable()
        try:
            points=tuple(AccessPointInfo("02:00:00:00:00:%02x"%index,name,encryption="WPA2")
                         for index,name in enumerate(("Visible","__hidden__","","  "),1))
            table.set_access_points(points)
            table.set_masked(mask_ssid=True)
            table.select_all()
            self.assertEqual(table.selected_bssids(),(points[0].bssid,))
        finally:table.deleteLater()


    def test_stopping_keeps_finalization_status_despite_late_progress(self):
        self.service.task_controller.begin("pmkid_global","stopping")
        self.service.cancel_openwrt_task()
        previous=self.service.openwrt_snapshot.progress
        self.messages.clear()
        self.service._on_openwrt_pmkid_progress(PmkidCaptureUpdate(60,0))
        self.assertEqual(self.service.openwrt_snapshot.progress,previous)
        self.assertFalse(self.messages)
        self.service._on_openwrt_pmkid_progress(PmkidCaptureUpdate(61,0,"正在收尾。"))
        self.assertEqual(len(self.messages),1)


class ChannelClassificationTests(unittest.TestCase):
    def test_closed_command_channel_is_not_disconnection(self):
        from .backends.openwrt_backend import _ssh_lost_error
        original=RuntimeError("Channel closed.")
        result=_ssh_lost_error(NS(connected=True),original)
        self.assertNotIn("SSH 连接已断开",str(result))
        self.assertIn("仍可用",str(result))
        self.assertIs(result.__cause__,original)

    def test_actual_lost_connection_remains_failure(self):
        from .backends.openwrt_backend import _ssh_lost_error
        for connected,text in ((False,"Channel closed."),(True,"Socket is closed")):
            self.assertIn("SSH 连接已断开",str(_ssh_lost_error(NS(connected=connected),RuntimeError(text))))


    def test_channel_error_preserves_cleanup_failure(self):
        from .backends.openwrt_backend import _ssh_lost_error
        from .openwrt.models import CaptureCleanupError
        original=CaptureCleanupError("Channel closed.",("restore failed",))
        result=_ssh_lost_error(NS(connected=True),original)
        self.assertIsInstance(result,CaptureCleanupError)
        self.assertEqual(result.cleanup_errors,original.cleanup_errors)
