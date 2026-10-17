"""Offline regression for optional terminal history."""
import base64
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from .router_terminal_service import TerminalWorker

def result(**kw):
    values=dict(command_name='terminal_history',exit_code=0,stdout='',stderr='',cancelled=False,timed_out=False,elapsed_seconds=10.0)
    values.update(kw)
    return SimpleNamespace(**values)

class HistoryTests(unittest.TestCase):
    def make_worker(self, history):
        connection=object()
        ssh=Mock(connected=True,_client=connection)
        ssh.open_terminal.return_value.recv.return_value=b''
        ssh.open_terminal.return_value.send.side_effect=len
        runner=Mock()
        runner.run.side_effect=[result(stdout='tmux 3.5a'),history]
        worker=TerminalWorker(ssh,connection,runner=runner)
        states=[];notes=[];output=[]
        worker.status.connect(states.append)
        worker.historyDiagnostic.connect(notes.append)
        worker.output.connect(output.append)
        return worker,ssh,states,notes,output

    def test_optional_failures_preserve_session_and_interaction(self):
        for h in (result(exit_code=127,stderr='base64: not found'),
                  result(timed_out=True),result(stdout='invalid!'),RuntimeError('private text')):
            with self.subTest(case=repr(h)):
                w,ssh,states,notes,output=self.make_worker(h)
                w.enqueue(b'echo test\r');w.run()
                self.assertEqual(states,['persistent','connected','disconnected'])
                self.assertEqual(len(notes),1)
                self.assertNotIn('private text',notes[0])
                if getattr(h,'stderr',''):self.assertIn(h.stderr,notes[0])
                self.assertIn('new-session -A',ssh.open_terminal.call_args.kwargs['command'])
                ssh.open_terminal.return_value.send.assert_called_once_with(b'echo test\r')
                ssh.open_terminal.return_value.close.assert_called_once()
                ssh.close.assert_not_called()
                self.assertEqual(output,[])

    def test_cancel_or_replaced_connection_never_opens_terminal(self):
        for mode in ('cancel','replace','disconnect'):
            w,ssh,states,notes,_=self.make_worker(result())
            def run(name,*args,**kwargs):
                if name=='terminal_tmux':return result(stdout='tmux 3.5a')
                if mode=='cancel':w.stop()
                elif mode=='replace':ssh._client=object()
                else:ssh.connected=False
                return result(exit_code=1)
            w.runner.run.side_effect=run
            w.run()
            ssh.open_terminal.assert_not_called()
            self.assertNotIn('connected',states)
            self.assertEqual(notes,[])

    def test_valid_history_still_replays(self):
        w,ssh,states,notes,output=self.make_worker(result(stdout=base64.b64encode(b'progress').decode()))
        w.run()
        self.assertEqual(base64.b64decode(output[0]),b'progress')
        self.assertEqual(notes,[])
        self.assertIn('connected',states)

    def test_diagnostics_are_bounded(self):
        w,_,_,notes,_=self.make_worker(result(exit_code=1,stderr='x'*10000))
        w.run()
        self.assertLess(len(notes[0]),2400)

    def test_history_diagnostic_is_in_export_entries(self):
        from modules.main_pages.packet_capture.openwrt.router_terminal_page import RouterTerminalPage
        service=SimpleNamespace(owner=SimpleNamespace(),state='connected',
                                session_mode='persistent',history_diagnostic='base64: not found')
        page=SimpleNamespace(service=service,_device_name='fixture',_failure_detail='')
        self.assertIn(('base64: not found','warning'),RouterTerminalPage._diagnostic_entries(page))
