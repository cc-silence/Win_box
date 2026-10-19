"""防火墙授权会话测试；真实宿主仅运行不能修改规则的自检模式。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
from modules.platform_services.firewall_session import FirewallSession
from modules.platform_services.firewall_session_transport import PipeEndpoint,send_json,receive_json
from modules.platform_services.firewall_session_worker import validate_request,serve_connection
from modules.platform_services.firewall_session_host import host_command
from modules.platform_services import local_gpo_firewall as gpo

class FakePipe:
    def __init__(self):
        self.ready=True;self.closed=False;self.requests=[]
    def send_bytes(self,data):
        self.requests.append(json.loads(data))
    def poll(self,timeout):
        return True
    def recv_bytes(self,maximum):
        if self.ready:
            self.ready=False
            return b'{"success":true,"ready":true,"pid":123}'
        return b'{"success":true}'
    def close(self):self.closed=True

class SessionTests(unittest.TestCase):
    def session(self):
        pipe=FakePipe()
        host=MagicMock(pid=123);host.alive.return_value=True
        endpoint=MagicMock(address="fixture");endpoint.accept.return_value=pipe
        launcher=MagicMock(return_value=host)
        session=FirewallSession(launcher,lambda:endpoint)
        self.addCleanup(session.close)
        return session,launcher,host,endpoint,pipe

    def test_sequential_and_concurrent_updates_share_one_authorization(self):
        s,launch,host,endpoint,pipe=self.session()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:s.request({"operation":"self_test"}),range(8)))
        self.assertTrue(all(r["success"] for r in results))
        self.assertEqual(launch.call_count,1)
        self.assertEqual(len(pipe.requests),8)
        s.close()
        self.assertTrue(pipe.closed)
        host.close.assert_called_once()

    def test_backend_failure_keeps_session_but_timeout_does_not_replay(self):
        s,launch,host,endpoint,pipe=self.session()
        self.assertTrue(s.request({"operation":"self_test"})["success"])
        pipe.recv_bytes=lambda size:b'{"success":false,"error":"fixture"}'
        self.assertFalse(s.request({"operation":"self_test"})["success"])
        self.assertEqual(launch.call_count,1)
        pipe.poll=lambda timeout:False
        self.assertFalse(s.request({"operation":"self_test"},100)["success"])
        self.assertTrue(pipe.closed)
        self.assertEqual(launch.call_count,1)

    def test_uac_cancel_closes_pending_endpoint_and_never_falls_back(self):
        endpoint=MagicMock(address="fixture")
        launcher=MagicMock(side_effect=PermissionError("cancelled"))
        s=FirewallSession(launcher,lambda:endpoint)
        self.addCleanup(s.close)
        self.assertFalse(s.request({"operation":"self_test"})["success"])
        endpoint.close.assert_called_once()
        launcher.assert_called_once()
        endpoint.accept.assert_not_called()

    def test_malformed_requests_never_launch_admin_host(self):
        s,launch,*_=self.session()
        for request in ({}, {"operation":"execute","command":"cmd.exe"},{"operation":"ensure","owner":"foreign","rules":[]},
                        {"operation":"self_test","path":"fixture"}):
            self.assertFalse(s.request(request)["success"])
        launch.assert_not_called()

    def test_closed_session_cannot_start_again(self):
        s,launch,*_=self.session();s.close()
        self.assertFalse(s.request({"operation":"self_test"})["success"])
        launch.assert_not_called()

    def test_public_api_keeps_request_timeout_and_result(self):
        value={"operation":"self_test"}
        with patch("modules.platform_services.firewall_session.request_firewall",return_value={"success":True}) as request:
            self.assertTrue(gpo.run_elevated_request(value,150000)["success"])
            request.assert_called_once_with(value,150000)

    def test_worker_rejects_script_and_limits_owner_and_remote_paths(self):
        for request in ({"operation":"ensure","owner":"startup","rules":[{"name":"x","program":"relative.exe"}]},
                        {"operation":"ensure","owner":"startup","rules":[{"name":"x","program":"//server/share/app.exe"}]},
                        {"operation":"ensure","owner":"update:id","rules":[{"name":"x","program":"C:/app.exe","command":"cmd"}]}):
            with self.assertRaises(ValueError):validate_request(request)

    def test_worker_revalidates_each_request_and_does_not_apply_in_self_test(self):
        apply=MagicMock()
        pipe=MagicMock()
        messages=[{"operation":"ensure","owner":"startup","rules":[{"name":"fixture","program":"C:/fixture.exe"}]},EOFError()]
        with patch("modules.platform_services.firewall_session_worker.receive_json",side_effect=messages),patch("modules.platform_services.firewall_session_worker.send_json") as send:
            serve_connection(pipe,apply=apply,self_test_only=True)
        apply.assert_not_called()
        self.assertFalse(send.call_args.args[1]["success"])

    def test_native_reuse_peer_identity_and_eof_shutdown_without_uac(self):
        endpoint=PipeEndpoint();pipe=None;child=None
        try:
            exe,args,cwd=host_command(endpoint.address,os.getpid(),self_test=True)
            child=subprocess.Popen([str(exe),*args],cwd=cwd,creationflags=subprocess.CREATE_NO_WINDOW)
            pipe=endpoint.accept(SimpleNamespace(pid=child.pid,handle=int(child._handle)),10000)
            self.assertEqual(receive_json(pipe,5)["pid"],child.pid)
            for _ in range(2):
                send_json(pipe,{"operation":"self_test"})
                self.assertTrue(receive_json(pipe,5)["self_test"])
            pipe.close();pipe=None
            child.wait(timeout=5);self.assertEqual(child.returncode,0)
        finally:
            if pipe:pipe.close()
            endpoint.close()
            if child and child.poll() is None:child.kill();child.wait(timeout=3)

    def test_source_and_frozen_command_contract(self):
        exe,args,cwd=host_command("fixture",1)
        self.assertEqual(exe.name.lower(),"pythonw.exe")
        self.assertIn("main.py",args[0])
        with patch("modules.platform_services.firewall_session_host.sys.frozen",True,create=True):
            exe,args,cwd=host_command("fixture",1)
            self.assertEqual(exe,Path(sys.executable))
            self.assertEqual(args[0],"--firewall-session")


    def test_queue_wait_has_deadline_and_does_not_start_host(self):
        s,launch,*_=self.session()
        s._lock.acquire()
        try:
            result=s.request({"operation":"self_test"},10)
        finally:
            s._lock.release()
        self.assertFalse(result["success"])
        launch.assert_not_called()

    def test_shutdown_rejects_late_background_requests(self):
        from modules.platform_services import firewall_session as service
        with patch.object(service,"_shutting_down",False),patch.object(service,"_session",None),patch.object(service,"FirewallSession") as factory:
            service.close_firewall_session()
            self.assertFalse(service.request_firewall({"operation":"self_test"})["success"])
            factory.assert_not_called()

    def test_native_wrong_peer_pid_is_rejected(self):
        endpoint=PipeEndpoint();child=None
        try:
            exe,args,cwd=host_command(endpoint.address,os.getpid(),self_test=True)
            child=subprocess.Popen([str(exe),*args],cwd=cwd,creationflags=subprocess.CREATE_NO_WINDOW)
            with self.assertRaises(PermissionError):
                endpoint.accept(SimpleNamespace(pid=child.pid+1,handle=int(child._handle)),10000)
            child.wait(timeout=5)
        finally:
            endpoint.close()
            if child and child.poll() is None:child.kill();child.wait(timeout=3)

    def test_close_hook_releases_only_existing_session(self):
        from modules.desktop_shell.application_bootstrap import _close_firewall_authorization
        module=MagicMock()
        with patch.dict(sys.modules,{"modules.platform_services.firewall_session":module}):
            _close_firewall_authorization()
        module.close_firewall_session.assert_called_once()

if __name__=="__main__":unittest.main()
