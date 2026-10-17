"""依赖分组离线回归；远端探测与安装均使用模拟，不访问真实路由器。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from modules.capture_services.openwrt.package_manager import PackageManager

import unittest
from dataclasses import replace
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from PySide6.QtCore import QObject,Signal,QThread
from PySide6.QtWidgets import QApplication,QWidget
from .dependency_service import OpenWrtDependencyService
from .task_controller import CaptureTaskController
from .openwrt.dependency_manager import OpenWrtDependencyManager
from .openwrt.models import OpenWrtSessionSnapshot,OpenWrtDeviceInfo,OpenWrtConnectionState,DependencyInfo,DependencyState
from .openwrt.signal_manager import SignalError


def info(state):
    return DependencyInfo("sftp","文件传输",DependencyState(state),("openssh-sftp-server",) if state=="missing" else (),"fixture")
def command(stdout):
    return NS(stdout=stdout,exit_code=0,cancelled=False,timed_out=False)


class Owner(QObject):
    openwrtSnapshotChanged=Signal(object)
    activityChanged=Signal()
    settingsMessageGenerated=Signal(str,str)
    def __init__(self):
        super().__init__()
        self._shutting_down=False
        self.worker=None
        ssh=NS(_client=object(),host_fingerprint="fixture",connected=True,open_sftp=Mock(),drop_sftp=Mock())
        snapshot=OpenWrtSessionSnapshot(connection_state=OpenWrtConnectionState.CONNECTED,
            device=OpenWrtDeviceInfo(sftp_available=False),
            dependencies=(DependencyInfo("scan","scan",DependencyState.READY),info("missing")))
        self.openwrt_backend=NS(ssh_client=ssh,command_runner=NS(ssh_client=ssh,run=Mock()),
            snapshot=snapshot,pmkid_capture=NS(tool_selection=None))
        self.task_controller=CaptureTaskController(self)
        self.task_controller.stateChanged.connect(self._state)
        self.dependency_service=OpenWrtDependencyService(self)
    @property
    def openwrt_snapshot(self):return self.openwrt_backend.snapshot
    @property
    def is_busy(self):return self.task_controller.busy
    def _state(self,state,kind,session):
        self.openwrt_backend.snapshot=replace(self.openwrt_snapshot,task_state=state)
        self.openwrtSnapshotChanged.emit(self.openwrt_snapshot)
        self.activityChanged.emit()
    def _start_openwrt_worker(self,*args):self.worker=args
    def run(self):
        args=self.worker;self.worker=None
        try:result=args[1](args[2],args[6])
        except Exception as exc:args[4](str(exc),repr(exc))
        else:args[3](result)


class DependencyGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.owner=Owner();self.service=self.owner.dependency_service
        self.service.manager.install_all=Mock(return_value=(info("ready"),))
        self.service.manager.check_sftp=Mock(return_value=info("ready"))
    def tearDown(self):self.owner.deleteLater();self.app.processEvents()

    def test_capture_install_excludes_sftp_and_preserves_state(self):
        self.service.manager.install_all.return_value=(DependencyInfo("scan","scan",DependencyState.READY),)
        self.assertTrue(self.service.install_async({"scan":True},scope="capture"))
        self.owner.run()
        self.assertFalse(self.service.manager.install_all.call_args.kwargs["include_sftp"])
        self.assertEqual(next(x for x in self.owner.openwrt_snapshot.dependencies if x.key=="sftp").state,DependencyState.MISSING)

    def test_common_installs_once_merges_only_sftp_and_rebuilds(self):
        self.assertTrue(self.service.install_async({},sftp_only=True))
        self.assertEqual(self.service.task.group,"common")
        self.assertFalse(self.service.install_async({},sftp_only=True))
        self.owner.run()
        self.assertTrue(self.owner.openwrt_snapshot.device.sftp_available)
        self.assertEqual(next(x for x in self.owner.openwrt_snapshot.dependencies if x.key=="scan").state,DependencyState.READY)
        self.assertIsNone(self.service.task)

    def test_cancel_reprobes_and_preserves_first_error(self):
        self.service.manager.install_all.side_effect=InterruptedError("安装已取消")
        done=Mock();self.service.taskFinished.connect(done)
        self.service.install_async({},sftp_only=True)
        session=self.service.task.session_id
        self.assertFalse(self.service.cancel("old"))
        self.assertTrue(self.service.cancel(session))
        self.owner.run()
        self.service.manager.check_sftp.assert_called_once()
        self.assertIn("已取消",done.call_args.args[2])
        self.assertFalse(done.call_args.args[1])
        self.assertTrue(self.owner.openwrt_snapshot.device.sftp_available)

    def test_failure_reprobe_not_false_success(self):
        self.service.manager.install_all.side_effect=RuntimeError("fixture install failure")
        self.service.manager.check_sftp.return_value=info("unknown")
        self.service.install_async({},sftp_only=True);self.owner.run()
        self.assertIsNone(self.owner.openwrt_snapshot.device.sftp_available)
        self.assertEqual(next(x for x in self.owner.openwrt_snapshot.dependencies if x.key=="sftp").state,DependencyState.UNKNOWN)

    def test_reported_success_without_usable_service_is_failure(self):
        done=Mock();self.service.taskFinished.connect(done)
        self.service.manager.install_all.return_value=(info("missing"),)
        self.service.install_async({},sftp_only=True);self.owner.run()
        self.assertFalse(done.call_args.args[1])
        self.assertFalse(self.owner.openwrt_snapshot.device.sftp_available)

    def test_changed_connection_ignores_result_and_reprobe(self):
        self.service.install_async({},sftp_only=True)
        self.owner.openwrt_backend.ssh_client._client=object()
        before=self.owner.openwrt_snapshot
        self.owner.run()
        self.assertEqual(before.dependencies,self.owner.openwrt_snapshot.dependencies)
        self.service.manager.install_all.assert_not_called()
        self.service.manager.check_sftp.assert_not_called()

    def test_check_is_readonly_and_scope_state(self):
        self.service.check_common_async()
        self.assertEqual(self.service.task.action,"check")
        self.owner.run()
        self.service.manager.install_all.assert_not_called()
        self.service.manager.check_sftp.assert_called_once()

    def test_capture_uninstall_checks_removed_tools_not_system_features(self):
        done=Mock();self.service.taskFinished.connect(done)
        for state,success in ((DependencyState.MISSING,True),(DependencyState.READY,False),(DependencyState.UNKNOWN,False)):
            with self.subTest(state=state):
                self.service.manager.uninstall_packages=Mock(return_value=(
                    DependencyInfo("scan","scan",state),
                    DependencyInfo("password","base system",DependencyState.READY)))
                self.service.uninstall_async({"scan":True,"password":True},["aircrack-ng"],scope="capture")
                self.owner.run();self.assertEqual(done.call_args.args[1],success)

    def test_uninstall_ignores_unrelated_ready_feature(self):
        done=Mock();self.service.taskFinished.connect(done)
        self.service.manager.uninstall_packages=Mock(return_value=(
            DependencyInfo("pmkid","pmkid",DependencyState.MISSING),
            DependencyInfo("scan","scan",DependencyState.READY)))
        self.service.uninstall_async({"scan":True,"pmkid":True},["hcxdumptool"],scope="capture")
        self.owner.run();self.assertTrue(done.call_args.args[1])

    def test_package_failure_detail_only_in_export_attachment(self):
        import tempfile,zipfile,json
        from pathlib import Path
        from modules.log_services import export_logs
        failure=SignalError("environment","dependency refusal")
        failure.package_diagnostic="dependency_package_plan exit=1\nPackage iw is depended upon by packages:\n example-ui"
        self.service.manager.uninstall_packages=Mock(side_effect=failure)
        messages=[];self.owner.settingsMessageGenerated.connect(lambda text,level:messages.append((text,level)))
        with tempfile.TemporaryDirectory() as folder,patch('modules.capture_services.openwrt.workspace.local_session_root',return_value=Path(folder)):
            self.service.uninstall_async({"scan":True},["aircrack-ng"],scope="capture");self.owner.run()
            self.assertFalse(any('example-ui' in text for text,level in messages))
            references=tuple((ref,1) for ref in self.service.diagnostic_references())
            destination=Path(folder)/'export.zip'
            result=export_logs(destination,'router',messages,references=references)
            self.assertEqual(result['diagnostics_included'],1)
            with zipfile.ZipFile(destination) as archive:
                self.assertIsNone(archive.testzip())
                index=json.loads(archive.read('diagnostic-index.json'))
                self.assertIn('example-ui',archive.read(index['attachments'][0]['file']).decode())

    def test_capture_uninstall_list_isolated(self):
        self.assertNotIn("openssh-sftp-server",self.service.installed_packages((info("ready"),),include_sftp=False))
        self.service.manager.uninstall_packages=Mock(return_value=())
        self.service.uninstall_async({"scan":True},["aircrack-ng"],scope="capture")
        self.owner.run()
        self.assertFalse(self.service.manager.uninstall_packages.call_args.kwargs["include_sftp"])

    def test_common_uninstall_missing_is_success_and_capture_preserved(self):
        done=Mock();self.service.taskFinished.connect(done)
        self.service.manager.uninstall_packages=Mock(return_value=(info("missing"),))
        self.assertTrue(self.service.uninstall_async({},["openssh-sftp-server"],scope="common"))
        self.assertEqual(self.service.task.action,"uninstall")
        self.assertFalse(self.service.uninstall_async({},scope="common"))
        self.owner.run()
        self.assertTrue(done.call_args.args[1])
        self.assertFalse(self.owner.openwrt_snapshot.device.sftp_available)
        self.assertEqual(next(x for x in self.owner.openwrt_snapshot.dependencies if x.key=="scan").state,DependencyState.READY)
        self.assertEqual(self.service.manager.uninstall_packages.call_args.args[4],("openssh-sftp-server",))

    def test_common_uninstall_cannot_remove_other_packages(self):
        with self.assertRaises(ValueError):
            self.service.uninstall_async({},["aircrack-ng"],scope="common")
        self.assertIsNone(self.owner.worker)

    def test_uninstall_still_available_is_not_false_success(self):
        done=Mock();self.service.taskFinished.connect(done)
        self.service.manager.uninstall_packages=Mock(return_value=(info("ready"),))
        self.service.uninstall_async({},scope="common");self.owner.run()
        self.assertFalse(done.call_args.args[1])
        self.assertTrue(self.owner.openwrt_snapshot.device.sftp_available)

    def test_uninstall_cancel_reprobes_without_continuing_removal(self):
        done=Mock();self.service.taskFinished.connect(done)
        self.service.manager.uninstall_packages=Mock(side_effect=InterruptedError("卸载已取消"))
        self.service.manager.check_sftp.return_value=info("ready")
        self.service.uninstall_async({},scope="common")
        session=self.service.task.session_id
        self.service.cancel(session);self.owner.run()
        self.service.manager.check_sftp.assert_called_once()
        self.assertFalse(done.call_args.args[1])
        self.assertTrue(self.owner.openwrt_snapshot.device.sftp_available)

    def test_common_uninstall_connection_change_ignored(self):
        self.service.manager.uninstall_packages=Mock(return_value=(info("missing"),))
        self.service.uninstall_async({},scope="common")
        self.owner.openwrt_backend.ssh_client._client=object()
        self.owner.run()
        self.service.manager.uninstall_packages.assert_not_called()
        self.assertEqual(next(x for x in self.owner.openwrt_snapshot.dependencies if x.key=="scan").state,DependencyState.READY)

    def test_shutdown_skips_reprobe(self):
        self.service.manager.install_all.side_effect=RuntimeError("fixture failure")
        self.service.install_async({},sftp_only=True)
        self.owner._shutting_down=True
        self.owner.run()
        self.service.manager.check_sftp.assert_not_called()


class SftpUninstallTests(unittest.TestCase):
    def test_only_confirmed_file_transfer_package_removed_and_retested(self):
        manager=OpenWrtDependencyManager(Mock())
        manager.check=Mock(side_effect=[(info("ready"),),(info("missing"),)])
        manager._preflight=Mock(return_value=PackageManager('opkg'))
        manager._execute_stage=Mock(return_value="Removing package openssh-sftp-server from root...")
        manager._probe_sftp=Mock(return_value=False)
        result=manager.uninstall_packages({},True,Event(),selected=("openssh-sftp-server",))
        self.assertEqual(result[0].state,DependencyState.MISSING)
        self.assertEqual(manager._execute_stage.call_count,2)
        self.assertIn("--noaction",manager._execute_stage.call_args_list[0].args[1])
        self.assertEqual(manager._execute_stage.call_args.args[1],"opkg remove openssh-sftp-server")
        manager._probe_sftp.assert_called_once()


class SftpDetectionTests(unittest.TestCase):
    def setUp(self):
        self.ssh=NS(_client=object(),connected=True,open_sftp=Mock(),drop_sftp=Mock())
        self.runner=NS(ssh_client=self.ssh,run=Mock(return_value=command("MISSING")))
        self.manager=OpenWrtDependencyManager(self.runner)
    def test_protocol_success(self):
        self.assertEqual(self.manager.check_sftp(Event(),fresh=True).state,DependencyState.READY)
        self.ssh.drop_sftp.assert_called_once()
    def test_timeout_is_unknown_without_install_suggestion(self):
        self.ssh.open_sftp.side_effect=TimeoutError("fixture timeout")
        result=self.manager.check_sftp(Event())
        self.assertEqual(result.state,DependencyState.UNKNOWN)
        self.assertFalse(result.missing_packages)
        self.runner.run.assert_not_called()
    def test_confirmed_missing(self):
        self.ssh.open_sftp.side_effect=RuntimeError("fixture subsystem unavailable")
        self.assertEqual(self.manager.check_sftp(Event()).state,DependencyState.MISSING)
    def test_existing_but_broken_is_unknown(self):
        self.ssh.open_sftp.side_effect=RuntimeError("fixture subsystem unavailable")
        self.runner.run.return_value=command("PRESENT")
        self.assertEqual(self.manager.check_sftp(Event()).state,DependencyState.UNKNOWN)
    def test_presence_query_failure_is_unknown(self):
        self.ssh.open_sftp.side_effect=RuntimeError("fixture subsystem unavailable")
        self.runner.run.return_value=command("MISSING");self.runner.run.return_value.timed_out=True
        self.assertEqual(self.manager.check_sftp(Event()).state,DependencyState.UNKNOWN)
    def test_disconnect_and_cancel_propagate(self):
        self.ssh.open_sftp.side_effect=RuntimeError("fixture")
        self.ssh.connected=False
        with self.assertRaises(SignalError):self.manager.check_sftp(Event())
        self.ssh.connected=True;cancel=Event();cancel.set()
        with self.assertRaises(InterruptedError):self.manager.check_sftp(cancel)
    def test_capture_install_packages_exclude_sftp(self):
        self.manager.check=Mock(return_value=(DependencyInfo("scan","scan",DependencyState.MISSING,("aircrack-ng",)),info("missing")))
        self.manager._install_online=Mock();self.manager._probe_sftp=Mock()
        self.manager.install_all({"scan":True},False,NS(),None,Event(),include_sftp=False)
        self.assertEqual(self.manager._install_online.call_args.args[0],["aircrack-ng"])
        self.manager._probe_sftp.assert_not_called()
    def test_capture_uninstall_rejects_sftp(self):
        with self.assertRaises(ValueError):self.manager.uninstall_packages({},True,Event(),selected=["openssh-sftp-server"],include_sftp=False)


class CommonSectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        from modules.main_pages.packet_capture.openwrt.common_tool_section import CommonToolSection
        self.owner=Owner();self.parent=QWidget()
        self.section=CommonToolSection(self.parent,self.owner)
        self.parent.show();self.section.card.show();self.section._task_changed(self.owner.dependency_service.task)
    def tearDown(self):
        self.section.dispose();self.parent.deleteLater();self.owner.deleteLater();self.app.processEvents()
    def test_states_and_button_visibility(self):
        for state,label,button in (("ready","已安装",True),("missing","未安装",True),("unknown","检测失败",True),("checking","检测中",True)):
            snapshot=replace(self.owner.openwrt_snapshot,dependencies=(info(state),))
            self.section.apply_snapshot(snapshot)
            self.assertEqual(self.section.status.text(),label)
            self.assertEqual(not self.section.button.isHidden(),button)
        snapshot=replace(self.owner.openwrt_snapshot,connection_state=OpenWrtConnectionState.CONNECTING)
        self.section.apply_snapshot(snapshot)
        self.assertEqual(self.section.status.text(),"检测中")
        self.assertFalse(self.section.button.isEnabled())
    def test_install_confirm_running_dialog_and_ready(self):
        from modules.common_widgets.common_dialogs import ConfirmDialog
        self.owner.dependency_service.manager.install_all=Mock(return_value=(info("ready"),))
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Accepted):
            self.section._clicked()
        self.assertEqual(self.section.button.text(),"安装中")
        self.assertFalse(self.section.button.isEnabled())
        self.assertEqual(self.section.dialog.bar.maximum(),0)
        self.owner.run()
        self.assertEqual(self.section.status.text(),"已安装")
        self.assertFalse(self.section.button.isHidden())
        self.assertEqual(self.section.button.text(),"卸载")
    def test_uninstall_confirmation_running_and_missing(self):
        from modules.common_widgets.common_dialogs import ConfirmDialog
        self.owner.openwrt_backend.snapshot=replace(self.owner.openwrt_snapshot,dependencies=(info("ready"),))
        self.section.apply_snapshot(self.owner.openwrt_snapshot)
        self.assertEqual(self.section.button.text(),"卸载")
        self.owner.dependency_service.manager.uninstall_packages=Mock(return_value=(info("missing"),))
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Accepted):
            self.section._clicked()
        self.assertEqual(self.section.button.text(),"卸载中")
        self.assertFalse(self.section.button.isEnabled())
        self.assertEqual(self.section.dialog.bar.maximum(),0)
        self.owner.run()
        self.assertEqual(self.section.status.text(),"未安装")
        self.assertEqual(self.section.button.text(),"安装")

    def test_uninstall_confirmation_cancel_keeps_ready(self):
        from modules.common_widgets.common_dialogs import ConfirmDialog
        self.owner.openwrt_backend.snapshot=replace(self.owner.openwrt_snapshot,dependencies=(info("ready"),))
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Rejected):
            self.section._clicked()
        self.assertIsNone(self.owner.worker)

    def test_rebuild_reads_active_state_and_dispose_does_not_cancel(self):
        self.owner.dependency_service.install_async({},sftp_only=True)
        self.section.dispose()
        from modules.main_pages.packet_capture.openwrt.common_tool_section import CommonToolSection
        self.section=CommonToolSection(self.parent,self.owner)
        self.parent.show();self.section.card.show();self.section._task_changed(self.owner.dependency_service.task)
        self.assertEqual(self.section.button.text(),"安装中")
        session=self.owner.dependency_service.task.session_id
        self.assertEqual(session,self.section.dialog_session)
        self.assertFalse(self.owner.worker[2].is_set())
    def test_cancel_confirmation_does_not_start(self):
        from modules.common_widgets.common_dialogs import ConfirmDialog
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Rejected):self.section._clicked()
        self.assertIsNone(self.owner.worker)
    def test_unknown_recheck_not_install(self):
        self.owner.openwrt_backend.snapshot=replace(self.owner.openwrt_snapshot,dependencies=(info("unknown"),))
        self.section._clicked()
        self.assertEqual(self.owner.dependency_service.task.action,"check")


class ToolPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def test_pmkid_buttons_follow_tool_and_task(self):
        from modules.main_pages.packet_capture.openwrt.compatible_tool_section import CompatibleToolSection
        class Management(QObject):
            completed=Signal(str,object);failed=Signal(str,str)
            def __init__(self,owner):
                super().__init__(owner);self.owner=owner
                self.manager=NS(ssh=owner.openwrt_backend.ssh_client)
                self.tools=NS(backend=owner.openwrt_backend)
                self.cancel=Mock()
            def submit(self,action):return "fixture-task"
        owner=Owner();parent=QWidget();service=Management(owner)
        section=CompatibleToolSection(parent,service)
        self.assertTrue(section.reset_button.isHidden())
        self.assertTrue(section.cancel_button.isHidden())
        self.assertEqual(len(section.buttons),3)
        owner.openwrt_backend.pmkid_capture.tool_selection=(service.manager.ssh._client,"/tmp/winbox-compatible-fixture/tool")
        section.apply_snapshot(None)
        self.assertFalse(section.reset_button.isHidden())
        self.assertIn("兼容工具",section.current_tool.text())
        section.check()
        self.assertFalse(section.cancel_button.isHidden())
        self.assertFalse(section.check_button.isEnabled())
        self.assertEqual(section.check_button.text(),"检测中")
        service.failed.emit("fixture-task","fixture failure")
        self.assertEqual(section.check_button.text(),"检查并安装兼容工具")
        section.check()
        section.cancel()
        service.cancel.assert_called_once_with("fixture-task")
        owner.openwrt_backend.ssh_client._client=object()
        section.apply_snapshot(None)
        self.assertTrue(section.reset_button.isHidden())
        section.dispose();parent.deleteLater();owner.deleteLater()

    def test_capture_button_does_not_claim_common_install(self):
        from modules.main_pages.packet_capture.openwrt.dependency_section import DependencySection
        owner=Owner();parent=QWidget()
        section=DependencySection(parent,{},Mock(),owner.dependency_service)
        owner.dependency_service.install_async({},sftp_only=True)
        snapshot=replace(owner.openwrt_snapshot,task_type=NS(value="dependency_install"),task_state="starting")
        section.apply_snapshot(snapshot)
        self.assertEqual(section.install_button.text(),"检查并安装抓包依赖")
        parent.deleteLater();owner.deleteLater()

    def test_actual_worker_callbacks_on_ui_thread(self):
        import time
        from .capture_service import CaptureService
        class RealOwner(Owner):
            def __init__(self):super().__init__();self._openwrt_workers={}
            def _start_openwrt_worker(self,*args):CaptureService._start_openwrt_worker(self,*args)
            def _cleanup_openwrt_worker(self,key):
                self._openwrt_workers.pop(key,None);self.activityChanged.emit()
        owner=RealOwner();service=owner.dependency_service
        service.manager.install_all=Mock(side_effect=lambda *a,**k:(a[5]("fixture stage","info"),(info("ready"),))[1])
        threads=[]
        service.taskFinished.connect(lambda *args:threads.append(QThread.currentThread()))
        self.assertTrue(service.install_async({},sftp_only=True))
        deadline=time.monotonic()+5
        while owner._openwrt_workers and time.monotonic()<deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertFalse(owner._openwrt_workers)
        self.assertEqual(threads,[self.app.thread()])
        self.assertTrue(owner.openwrt_snapshot.device.sftp_available)
        owner.deleteLater()


class TerminalDependencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.owner=Owner();self.service=self.owner.dependency_service
    def tearDown(self):self.owner.deleteLater();self.app.processEvents()
    @staticmethod
    def item(state):return DependencyInfo('terminal','terminal',DependencyState(state),('tmux',) if state=='missing' else ())
    def test_install_and_uninstall_are_isolated_and_retested(self):
        before=self.owner.openwrt_snapshot.dependencies
        self.service.manager.install_all=Mock(return_value=(self.item('ready'),))
        self.service.install_async({'terminal':True},scope='terminal')
        self.assertFalse(self.service.install_async({},sftp_only=True))
        self.owner.run()
        self.assertEqual(self.service.manager.install_all.call_args.args[0],{'terminal':True})
        self.assertFalse(self.service.manager.install_all.call_args.kwargs['include_sftp'])
        self.assertEqual(tuple(x for x in self.owner.openwrt_snapshot.dependencies if x.key!='terminal'),before)
        self.service.manager.uninstall_packages=Mock(return_value=(self.item('missing'),))
        self.service.uninstall_async({'terminal':True},['tmux'],scope='terminal');self.owner.run()
        self.assertEqual(self.service.manager.uninstall_packages.call_args.args[4],('tmux',))
        self.assertEqual(next(x for x in self.owner.openwrt_snapshot.dependencies if x.key=='terminal').state,DependencyState.MISSING)
        with self.assertRaises(ValueError):self.service.uninstall_async({},['aircrack-ng'],scope='terminal')
    def test_readonly_terminal_recheck(self):
        self.service.manager.check_terminal=Mock(return_value=self.item('ready'))
        self.service.manager.install_all=Mock()
        self.service.check_terminal_async();self.owner.run()
        self.service.manager.check_terminal.assert_called_once();self.service.manager.install_all.assert_not_called()
    def test_disconnect_preserves_first_stage_and_never_reprobes(self):
        def fail(*args,**kwargs):
            self.owner.openwrt_backend.ssh_client.connected=False
            raise RuntimeError('dependency_update first failure')
        self.service.manager.install_all=Mock(side_effect=fail)
        self.service.manager.check_terminal=Mock()
        done=Mock();self.service.taskFinished.connect(done)
        self.service.install_async({'terminal':True},scope='terminal');self.owner.run()
        self.assertFalse(done.call_args.args[1]);self.assertIn('dependency_update first failure',done.call_args.args[2])
        self.service.manager.check_terminal.assert_not_called()
    def test_optional_probe_timeout_is_unknown_not_missing(self):
        manager=self.service.manager
        manager.command_runner.run.return_value=NS(exit_code=-1,stdout='',stderr='',cancelled=False,timed_out=True)
        self.assertEqual(manager.check_terminal(Event()).state,DependencyState.UNKNOWN)
    def test_terminal_row_persists_after_success_and_offers_uninstall(self):
        from modules.main_pages.packet_capture.openwrt.common_tool_section import CommonToolSection
        from modules.common_widgets.common_dialogs import ConfirmDialog
        parent=QWidget();section=CommonToolSection(parent,self.owner);parent.show();section.card.show()
        self.owner.openwrt_backend.snapshot=replace(self.owner.openwrt_snapshot,dependencies=self.owner.openwrt_snapshot.dependencies+(self.item('ready'),))
        section.apply_snapshot(self.owner.openwrt_snapshot)
        self.assertEqual(section.terminal_button.text(),'卸载');self.assertFalse(section.terminal_button.isHidden())
        self.service.manager.uninstall_packages=Mock(return_value=(self.item('missing'),))
        with patch.object(ConfirmDialog,'exec',return_value=ConfirmDialog.Accepted):section._clicked('terminal')
        self.assertEqual(section.terminal_button.text(),'卸载中');self.assertFalse(section.terminal_button.isEnabled())
        self.owner.run();self.assertEqual(section.terminal_button.text(),'安装')
        section.dispose();parent.deleteLater();self.app.processEvents()
    def test_hidden_login_section_does_not_open_duplicate_progress(self):
        from modules.main_pages.packet_capture.openwrt.common_tool_section import CommonToolSection
        parent=QWidget();section=CommonToolSection(parent,self.owner)
        self.service.manager.install_all=Mock(return_value=(self.item('ready'),))
        self.service.install_async({'terminal':True},scope='terminal')
        self.assertIsNone(section.dialog)
        self.owner.run();section.dispose();parent.deleteLater();self.app.processEvents()

    def test_manager_removes_only_tmux_without_force_or_library_cleanup(self):
        manager=self.service.manager
        manager.check=Mock(side_effect=[(self.item('ready'),),(self.item('missing'),)])
        manager._preflight=Mock(return_value=PackageManager('opkg'));manager._execute_stage=Mock(return_value='Removing package tmux from root...')
        result=manager.uninstall_packages({'terminal':True},True,Event(),selected=['tmux'],include_sftp=False)
        command=manager._execute_stage.call_args.args[1]
        self.assertEqual(command.replace("'",''),'opkg remove tmux')
        self.assertNotIn('--force',command);self.assertNotIn('--autoremove',command)
        self.assertEqual(result[0].state,DependencyState.MISSING)
    def test_manager_preserves_transport_cause_and_install_stage(self):
        cause=ConnectionError('fixture')
        self.service.manager.command_runner.run.side_effect=cause
        with self.assertRaises(SignalError) as caught:
            self.service.manager._execute_stage('dependency_install_tmux','opkg install tmux',10,Event(),'install tmux')
        self.assertIn('install tmux',str(caught.exception));self.assertIs(caught.exception.__cause__,cause)


class PackageFailureDiagnosticTests(unittest.TestCase):
    def test_refused_plan_never_runs_removal_and_keeps_sanitized_output(self):
        for exit_code in (0,1):
            with self.subTest(exit_code=exit_code):
                output="Package iw is depended upon by packages:\n example-ui\npassword=private-fixture"
                runner=NS(run=Mock(return_value=NS(stdout=output,stderr='',exit_code=exit_code,timed_out=False,cancelled=False)))
                manager=OpenWrtDependencyManager(runner)
                with self.assertRaises(SignalError) as caught:
                    manager._package_change(PackageManager('opkg'),('iw',),Event(),remove=True)
                self.assertNotIn('DNS',str(caught.exception))
                self.assertIn('example-ui',caught.exception.package_diagnostic)
                self.assertNotIn('private-fixture',caught.exception.package_diagnostic)
                self.assertEqual(runner.run.call_count,1)
                self.assertIn('--noaction',runner.run.call_args.args[1])

    def test_diagnostics_are_bounded_and_keep_both_streams(self):
        runner=NS(run=Mock(return_value=NS(stdout='x'*20000,stderr='dependency-error-tail',exit_code=1,timed_out=False,cancelled=False)))
        with self.assertRaises(SignalError) as caught:
            OpenWrtDependencyManager(runner)._execute_stage('dependency_package_plan','unused',10,Event(),'fixture')
        self.assertLess(len(caught.exception.package_diagnostic),8300)
        self.assertIn('dependency-error-tail',caught.exception.package_diagnostic)

    def test_wireless_dependency_refusal_is_plain_chinese(self):
        from .openwrt.package_manager import package_error_reason
        message=package_error_reason('Package iwinfo is depended upon by packages:\n kmod-cfg80211\nThese might cease to work')
        self.assertIn('\u65e0\u7ebf\u9a71\u52a8',message)
        self.assertIn('\u65e0\u7ebf\u4fe1\u606f\u67e5\u8be2',message)
        self.assertNotIn('kmod',message);self.assertNotIn('iwinfo',message)
