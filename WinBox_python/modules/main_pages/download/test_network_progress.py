"""检测与下载代理进度、端口和信息窗口线程回归。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from PySide6.QtCore import QObject, Signal, QThread
from PySide6.QtWidgets import QApplication, QFrame

from modules.network_policy import NetworkChannel
from modules.network_messages import describe_channel, attempt_message
from modules.version_services.script_runner import ScriptRunner
from modules.version_services.version_checker import VersionChecker
from modules.download_services.aria2_task_commands import Aria2TaskCommandService
from modules.main_pages.software_download_page import SoftwareDownloadPage

APP = QApplication.instance() or QApplication([])


class DownloadSignals(QObject):
    networkProgress = Signal(str,str,str)
    engineReady = Signal()
    engineStartFailed = Signal(str)


class ProgressPage(SoftwareDownloadPage):
    def __init__(self, checker, downloader):
        QFrame.__init__(self)
        self.version_checker = checker
        self.download_service = downloader
        self.row_by_id = {'a':{'node':{'name':'App A'}},'b':{'node':{'name':'App B'}}}
        self.messages = []
        self.threads = []
        self._connect_engine_signals()

    def _append_info(self, text, level='info'):
        self.messages.append((text,level))
        self.threads.append(QThread.currentThread())


class NetworkProgressTests(unittest.TestCase):
    def test_protocol_port_system_and_credentials(self):
        cases=[('http_proxy','http://user:private@localhost:8580','HTTP','localhost:8580'),
               ('socks_proxy','socks5h://localhost:9150','SOCKS5','localhost:9150'),
               ('system_proxy','socks5h://[::1]:9050','系统代理','[::1]:9050')]
        for name,url,protocol,address in cases:
            message=attempt_message('检测',NetworkChannel(name,'proxy',url))
            self.assertIn(protocol,message)
            self.assertIn(address,message)
            self.assertNotIn('private',message)
            self.assertNotIn('user:',message)
        self.assertIn('直连',attempt_message('下载',NetworkChannel('direct','direct')))
        self.assertIn('无效',describe_channel(NetworkChannel('proxy','proxy','socks5h://host:bad')))

    def test_detection_reports_before_each_attempt_and_actual_socks_port(self):
        runner=ScriptRunner(config_manager=object())
        events=[]
        runner.networkProgress.connect(lambda sid,message,level:events.append(('message',sid,message,level)))
        channels=[NetworkChannel('http_proxy','HTTP','http://127.0.0.1:8580'),
                  NetworkChannel('socks_proxy','SOCKS','socks5h://127.0.0.1:9150')]
        calls=[]
        def process(*args,**kwargs):
            calls.append(kwargs['env'])
            events.append(('process',))
            return (False,'timeout') if len(calls)==1 else (True,'{"success":true,"version":"1"}')
        with patch('modules.version_services.script_runner.allowed_channels',return_value=channels), patch.object(runner,'_run_script_process',side_effect=process), patch.object(runner,'_detect_system_proxy',return_value='none'), patch('modules.version_services.script_runner.ProxyBridgePool') as pool, patch('modules.version_services.script_runner.enrich_download_sizes',side_effect=lambda payload,env:payload):
            pool.return_value.__enter__.return_value.http_proxy.return_value='http://127.0.0.1:49999'
            ok,_=runner._run_with_system_then_proxy(Path('same.py'),'python',1000,download_mode='proxy',context_id='a')
        self.assertTrue(ok)
        self.assertEqual([event[0] for event in events],['message','process','message','message','process'])
        self.assertIn('8580',events[0][2])
        self.assertEqual(events[2][3],'warning')
        self.assertIn('9150',events[3][2])
        self.assertNotIn('49999',events[3][2])
        self.assertTrue(all(event[1]=='a' for event in events if event[0]=='message'))

    def test_async_workers_receive_context_for_both_script_types(self):
        runner=ScriptRunner(config_manager=object())
        for kind,path in [('python','same.py'),('bat','same.bat')]:
            with patch('modules.version_services.script_runner.Thread') as thread:
                runner.run_script_async(path,kind,context_id='b')
                self.assertEqual(thread.call_args.kwargs['args'][-1],'b')
                thread.return_value.start.assert_called_once()

    def test_download_message_precedes_rpc_and_keeps_original_port(self):
        events=[]
        commands=Aria2TaskCommandService(None,self.fail,lambda sid,text,level:events.append((sid,text,level)))
        self.addCleanup(commands.close_proxy_bridges)
        task=SimpleNamespace(software_id='a',filename='file',save_dir=None,url='https://fixture.invalid/file',
                             options={'https-proxy':'socks5h://localhost:9150','winbox-network-channel':'socks_proxy'})
        rpc=MagicMock()
        rpc.add_uri.side_effect=lambda *args:events.append(('rpc',)) or 'gid'
        with patch.object(commands._proxy_bridges,'http_proxy',return_value='http://127.0.0.1:49999'):
            self.assertEqual(commands.submit(rpc,task),'gid')
        self.assertIn('9150',events[0][1])
        self.assertNotIn('49999',events[0][1])
        self.assertEqual(events[1],('rpc',))
        self.assertEqual(rpc.add_uri.call_args.args[1]['https-proxy'],'http://127.0.0.1:49999')
        commands.build_options(task)
        self.assertEqual(len(events),2)

    def test_worker_messages_reach_information_window_without_cross_talk(self):
        checker=VersionChecker(config_manager=SimpleNamespace())
        downloader=DownloadSignals()
        page=ProgressPage(checker,downloader)
        self.addCleanup(page.deleteLater)
        def emit():
            checker.script_runner.networkProgress.emit('a','HTTP 127.0.0.1:8580','info')
            checker.script_runner.networkProgress.emit('b','SOCKS5 127.0.0.1:9150','info')
            downloader.networkProgress.emit('a','download SOCKS5 127.0.0.1:9150','info')
        worker=threading.Thread(target=emit)
        worker.start();worker.join(timeout=2)
        deadline=time.monotonic()+2
        while len(page.messages)<3 and time.monotonic()<deadline:
            APP.processEvents()
            time.sleep(0.01)
        self.assertEqual(len(page.messages),3)
        self.assertTrue(any(text.startswith('App A') and '8580' in text for text,_ in page.messages))
        self.assertTrue(any(text.startswith('App B') and '9150' in text for text,_ in page.messages))
        self.assertTrue(all(thread==APP.thread() for thread in page.threads))
        checker.cancel_check('b')
        checker.script_runner.networkProgress.emit('b','cancelled','info')
        downloader.networkProgress.emit('deleted','removed','info')
        APP.processEvents()
        self.assertEqual(len(page.messages),3)


if __name__=='__main__':
    unittest.main()
