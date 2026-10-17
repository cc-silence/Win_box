"""终端 PTY、取消、流量边界和文件联动离线回归，不连接真实路由器。"""
import os,base64,socket,time,unittest
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PySide6.QtCore import QObject,Signal
from PySide6.QtWidgets import QApplication
from .openwrt.ssh_client import OpenWrtSshClient
from .router_terminal_service import TerminalWorker,RouterTerminalService
from modules.main_pages.packet_capture.openwrt.router_terminal_page import RouterTerminalPage,terminal_command,terminal_url
from modules.common_widgets.common_dialogs import ConfirmDialog


class ChannelTests(unittest.TestCase):
    def test_pty_reuses_login_and_closes_failed_channel_only(self):
        ssh=OpenWrtSshClient();client=Mock();client.get_transport.return_value.is_active.return_value=True
        ssh._client=client;channel=client.get_transport.return_value.open_session.return_value
        self.assertIs(ssh.open_terminal(client,Event()),channel)
        channel.get_pty.assert_called_once_with(term="xterm-256color",width=80,height=24)
        channel.invoke_shell.assert_called_once()
        client.close.assert_not_called()
        channel.invoke_shell.side_effect=RuntimeError("private output")
        with self.assertRaises(RuntimeError):ssh.open_terminal(client,Event())
        self.assertTrue(ssh.connected);client.close.assert_not_called()
        channel.close.assert_called()

    def test_new_connection_and_pre_cancel_rejected(self):
        ssh=OpenWrtSshClient();ssh._client=Mock()
        with self.assertRaises(RuntimeError):ssh.open_terminal(object(),Event())
        event=Event();event.set()
        with self.assertRaises(InterruptedError):ssh.open_terminal(ssh._client,event)
        ssh._client.get_transport.return_value.open_session.assert_not_called()

    def test_input_and_output_memory_bounds(self):
        worker=TerminalWorker(Mock(),object())
        self.assertTrue(worker.enqueue(b"x"*65536))
        self.assertFalse(worker.enqueue(b"x"))
        worker.unacknowledged=32768;worker.acknowledge(32768)
        self.assertEqual(worker.unacknowledged,0)


class TerminalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        class Owner(QObject):
            openwrtSnapshotChanged=Signal(object)
            def __init__(owner):
                super().__init__();owner._shutting_down=False
                owner.openwrt_backend=SimpleNamespace(ssh_client=Mock(connected=True,_client=object()))
        self.owner=Owner();self.service=RouterTerminalService(self.owner)
        self.channel=Mock()
        def recv(count):time.sleep(0.01);raise socket.timeout()
        self.channel.recv.side_effect=recv
        self.channel.send.side_effect=lambda data:len(data)
        self.service.ssh.open_terminal.return_value=self.channel
    def pump(self,predicate):
        end=time.monotonic()+2
        while not predicate() and time.monotonic()<end:self.app.processEvents();time.sleep(0.01)
        self.assertTrue(predicate())
    def tearDown(self):
        self.service.stop();self.pump(lambda:not self.service.active);self.owner.deleteLater();self.app.processEvents()
    def test_interactive_input_resize_and_stop_preserve_login(self):
        self.assertTrue(self.service.start());self.pump(lambda:self.service.state=="connected")
        self.assertFalse(self.service.start())
        self.assertTrue(self.service.send("echo fixture\r"));self.service.resize(100,40)
        self.pump(lambda:self.channel.send.called)
        self.assertEqual(self.channel.send.call_args.args[0],b"echo fixture\r")
        self.service.stop();self.pump(lambda:not self.service.active)
        self.channel.close.assert_called_once()
        self.service.ssh.close.assert_not_called()
    def test_connection_change_stops_old_terminal_without_replay(self):
        self.service.start();self.pump(lambda:self.service.state=="connected")
        self.service.ssh._client=object();self.owner.openwrtSnapshotChanged.emit(None)
        self.pump(lambda:not self.service.active)
        self.channel.send.assert_not_called()
    def test_page_close_and_multiline_paste_confirmation(self):
        page=RouterTerminalPage(self.service)
        page._load_view=Mock();page.ready=True
        controls=[];page.bridge.control.connect(controls.append)
        self.service.start();self.pump(lambda:self.service.state=="connected")
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Rejected):
            page.confirm_paste("echo one\necho two")
            self.assertFalse(any('paste' in item for item in controls))
            page.close_terminal();self.assertTrue(self.service.active)
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Accepted):
            page.confirm_paste("echo one\necho two")
            self.assertTrue(any('paste' in item for item in controls))
            page.close_terminal();self.pump(lambda:not self.service.active)
        page.dispose();page.deleteLater()
    def test_script_confirmation_quotes_paths_and_uses_selected_connection(self):
        path="/root/test's script.sh"
        command=terminal_command(path,True)
        import shlex
        self.assertIn(shlex.quote("./test's script.sh"),command)
        self.assertIn("command -v bash",command)
        self.assertNotIn("\n",command)
        page=RouterTerminalPage(self.service);page._load_view=Mock();page.ready=True
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Rejected):
            self.assertFalse(page.open_path(path,True))
            self.assertFalse(self.service.active)
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Accepted):
            self.assertTrue(page.open_path(path,True))
            self.pump(lambda:self.channel.send.called)
            self.assertEqual(self.channel.send.call_args.args[0],("\x05\x15"+command+"\r").encode())
        self.service.stop();self.pump(lambda:not self.service.active)
        page.dispose();page.deleteLater()
    def test_directory_action_replaces_pending_input_and_sends_once(self):
        page=RouterTerminalPage(self.service);page._load_view=Mock();page.ready=True
        self.service.start();self.pump(lambda:self.service.state=="connected")
        self.service.send("cd stale trailing");self.pump(lambda:self.channel.send.called)
        self.channel.send.reset_mock()
        with patch.object(ConfirmDialog,"exec",return_value=ConfirmDialog.Accepted):
            self.assertTrue(page.open_path("/root/.winbox-tools"))
        self.pump(lambda:self.channel.send.called)
        self.assertEqual(self.channel.send.call_args.args[0],b"\x05\x15cd -- /root/.winbox-tools\r")
        page._status("connected");self.app.processEvents()
        self.channel.send.assert_called_once()
        page.dispose();page.deleteLater()

    def test_font_zoom_is_reversible_and_bounded(self):
        page=RouterTerminalPage(self.service);page.ready=True
        controls=[];page.bridge.control.connect(controls.append)
        page.bridge.zoom(1);self.assertEqual(page._font_size,15)
        page.bridge.zoom(-1);self.assertEqual(page._font_size,14)
        for _ in range(100):page.bridge.zoom(-1)
        self.assertEqual(page._font_size,8)
        for _ in range(100):page.bridge.zoom(1)
        self.assertEqual(page._font_size,32)
        page.set_light_theme(True);self.assertEqual(page._font_size,32)
        self.assertTrue(controls)
        page.dispose();page.deleteLater()

    def test_http_links_open_browser_without_terminal_input(self):
        page=RouterTerminalPage(self.service)
        url="http://192.168.11.1:8080/cap/302.cap"
        with patch('modules.main_pages.packet_capture.openwrt.router_terminal_page.QDesktopServices.openUrl',return_value=True) as browser:
            self.assertTrue(page.open_url(url))
            self.assertEqual(browser.call_args.args[0].toString(),url)
            self.channel.send.assert_not_called()
        for bad in ('javascript:alert(1)','file:///C:/data','http://user:password@example.com/','http://example.com/\nrun'):
            self.assertIsNone(terminal_url(bad))
        page.dispose();page.deleteLater()

    def test_copy_and_paste_icons_keep_clipboard_confirmation(self):
        page=RouterTerminalPage(self.service);page.ready=True
        self.assertEqual(page.copy_button.text(),'');self.assertEqual(page.paste_button.text(),'')
        self.assertFalse(page.copy_button.isEnabled())
        page.bridge.selectionChanged(True);self.assertTrue(page.copy_button.isEnabled())
        controls=[];page.bridge.control.connect(controls.append)
        page.copy_button.click();self.assertIn('copy',controls[-1])
        page.confirm_paste=Mock()
        QApplication.clipboard().setText('echo fixture')
        self.service.state='connected';page._status('connected');page.paste_button.click()
        page.confirm_paste.assert_called_once_with('echo fixture')
        page.dispose();page.deleteLater()

    def test_control_characters_in_paths_are_rejected(self):
        for path in ("relative","/root/a\nb.sh","/root/\x00"):
            with self.assertRaises(ValueError):terminal_command(path,True)


if __name__=="__main__":unittest.main()


class PersistentTerminalTests(unittest.TestCase):
    def test_pty_exec_attaches_without_invoking_another_shell(self):
        ssh=OpenWrtSshClient();client=Mock();client.get_transport.return_value.is_active.return_value=True
        ssh._client=client;channel=client.get_transport.return_value.open_session.return_value
        command='exec tmux -u -L winbox -f /dev/null new-session -A -s winbox-terminal'
        ssh.open_terminal(client,Event(),command=command)
        channel.exec_command.assert_called_once_with(command)
        channel.invoke_shell.assert_not_called()

    def test_missing_tmux_opens_working_plain_shell(self):
        app=QApplication.instance() or QApplication([])
        runner=Mock();runner.run.return_value=SimpleNamespace(exit_code=44,stdout='',cancelled=False,timed_out=False)
        connection=object();ssh=Mock(connected=True,_client=connection)
        channel=Mock();ssh.open_terminal.return_value=channel
        channel.recv.return_value=b''
        channel.send.side_effect=lambda data:len(data)
        worker=TerminalWorker(ssh,connection,runner=runner);states=[];worker.status.connect(states.append)
        worker.enqueue(b'echo test\r');worker.run()
        self.assertEqual(states,['plain_missing','connected','disconnected'])
        ssh.open_terminal.assert_called_once_with(connection,worker.cancel)
        self.assertEqual(channel.send.call_args.args[0],b'echo test\r')

    def test_detach_only_closes_client_and_reconnect_uses_same_remote_session(self):
        app=QApplication.instance() or QApplication([])
        runner=Mock();runner.run.side_effect=[SimpleNamespace(exit_code=0,stdout='tmux 3.3',cancelled=False,timed_out=False),SimpleNamespace(exit_code=0,stdout=base64.b64encode('saved progress'.encode()).decode(),cancelled=False,timed_out=False)]
        connection=object();ssh=Mock(connected=True,_client=connection);channel=Mock()
        worker=TerminalWorker(ssh,connection,runner=runner)
        ssh.open_terminal.return_value=channel
        channel.recv.side_effect=lambda count:worker.stop() or b''
        output=[];worker.output.connect(output.append);worker.run()
        self.assertIn('new-session -A -s winbox-terminal',ssh.open_terminal.call_args.kwargs['command'])
        self.assertIn('saved progress',base64.b64decode(output[0]).decode())
        channel.close.assert_called_once();channel.send.assert_not_called();ssh.close.assert_not_called()
        self.assertNotIn('kill-session',' '.join(call.args[1] for call in runner.run.call_args_list))

    def test_binary_file_executes_directly_in_its_directory(self):
        command=terminal_command('/root/a binary',True)
        self.assertEqual(command,"cd -- /root && './a binary'")
        self.assertNotIn('sh --',command)

    def test_plain_terminal_page_keeps_input_and_paste_enabled(self):
        app=QApplication.instance() or QApplication([])
        class Owner(QObject):
            openwrtSnapshotChanged=Signal(object)
        class Service(QObject):
            output=Signal(str);statusChanged=Signal(str);failureDetail=Signal(str)
        owner=Owner();service=Service();service.owner=owner
        service.ssh=SimpleNamespace(connected=True,_client=object());service.state='connected'
        service.session_mode='plain_missing';service.active=True
        page=RouterTerminalPage(service);page.ready=True
        controls=[];page.bridge.control.connect(controls.append);page._status('connected')
        self.assertTrue(page.paste_button.isEnabled());self.assertFalse(page.install_button.isHidden())
        self.assertIn('"connected": true',controls[0])
        self.assertIn('普通',page.status.text());self.assertIn('可正常输入',page.notice.text())
        service.session_mode='persistent';page._status('connected')
        self.assertTrue(page.install_button.isHidden())
        service.session_mode='plain_missing'
        snapshot=SimpleNamespace(device=SimpleNamespace(model='fixture'),dependencies=(SimpleNamespace(key='terminal',state=SimpleNamespace(value='ready')),))
        page._connection_changed(snapshot);self.assertTrue(page.install_button.isHidden())
        page.dispose();page.deleteLater();owner.deleteLater();app.processEvents()

    def test_failure_reports_stage_and_reason(self):
        app=QApplication.instance() or QApplication([])
        runner=Mock();runner.run.return_value=SimpleNamespace(exit_code=44,stdout='',cancelled=False,timed_out=False)
        connection=object();ssh=Mock(connected=True,_client=connection)
        ssh.open_terminal.side_effect=TimeoutError('timed out')
        worker=TerminalWorker(ssh,connection,runner=runner)
        states=[];details=[]
        worker.status.connect(states.append);worker.detail.connect(details.append)
        worker.run()
        self.assertEqual(states,['plain_missing','failed'])
        self.assertEqual(len(details),1)
        self.assertIn('打开终端通道',details[0]);self.assertIn('超时',details[0])

    def test_page_shows_failure_reason(self):
        app=QApplication.instance() or QApplication([])
        class Owner(QObject):
            openwrtSnapshotChanged=Signal(object)
        class Service(QObject):
            output=Signal(str);statusChanged=Signal(str);failureDetail=Signal(str)
        owner=Owner();service=Service();service.owner=owner
        service.ssh=SimpleNamespace(connected=True,_client=object());service.state='idle'
        service.session_mode='unknown';service.active=False
        page=RouterTerminalPage(service)
        service.failureDetail.emit('打开终端通道超时，路由器未响应；请检查路由器负载后重试。')
        self.assertIn('打开终端通道超时',page._failure_detail)
        service.state='failed';page._status('failed')
        self.assertIn('打开终端通道超时',page.status.text())
        page.export_button.deleteLater();page.dispose();page.deleteLater();owner.deleteLater();app.processEvents()
