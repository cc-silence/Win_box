"""Real HTTP tests for signed history retrieval and small-file threaded downloads."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import base64
import hashlib
import json
import tempfile
import threading
import unittest
import zlib
from dataclasses import replace
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from PySide6.QtCore import QEventLoop,QTimer
from PySide6.QtWidgets import QApplication
from modules.app_update_services.checker import UpdateChecker
from modules.app_update_services.manifest import canonical
from modules.app_update_services.transfer import UpdateTransfer
from modules.app_update_services.test_incremental import entry
from modules.network_policy import NetworkChannel,CHANNEL_DIRECT

APP=QApplication.instance() or QApplication([])


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.bodies={};self.calls=[];self.headers=[];test=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                test.calls.append(self.path);test.headers.append(dict(self.headers))
                data=test.bodies.get(self.path)
                status,data=data if isinstance(data,tuple) else (200 if data is not None else 404,data)
                self.send_response(status);self.end_headers()
                if data:self.wfile.write(data)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.base=f"http://127.0.0.1:{self.server.server_port}"
        self.key=Ed25519PrivateKey.generate()
        self.public=base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)).decode()
        self.files=[entry("WinBox.exe",b"already current application"),entry("user_scripts/provider.py",b"fixed provider")]
        self.catalog={"schema":1,"version":"2.0.12_alpha","files":self.files,"retired":[],"migrations":[],
                      "history":[{"version":f"2.0.{n}_alpha","notes":f"Changes {n}","published_at":"2026-10-19T12:00:00+08:00"} for n in range(8,13)]}
        data=canonical(self.catalog);sha=hashlib.sha256(data).hexdigest()
        self.payload=dict(schema=1,product="WinBox",platform="win-x64",version="2.0.12_alpha",notes="latest",url="https://example.com/full.zip",
                          size=100000000,sha256="a"*64,published_at="2026-10-19T12:00:00+08:00",catalog_url=self.base+"/catalog/"+sha+".json",
                          catalog_sha256=sha,catalog_size=len(data))
        self.signed=canonical({"payload":self.payload,"signature":base64.b64encode(self.key.sign(canonical(self.payload))).decode()})
        self.bodies["/manifest"]=self.signed;self.catalog_path="/catalog/"+sha+".json";self.bodies[self.catalog_path]=data
        for item,body in zip(self.files,[b"already current application",b"fixed provider"]):self.bodies["/blobs/"+item["blob_sha256"]+".z"]=zlib.compress(body,6)
        self.routes=[NetworkChannel(CHANNEL_DIRECT,"fixture")]
        self.patches=[patch("modules.network_policy.allowed_channels",return_value=self.routes),
                      patch("modules.app_update_services.checker.https_url",side_effect=lambda x:x),
                      patch("modules.app_update_services.manifest.https_url",side_effect=lambda x:x),
                      patch("modules.app_update_services.trust.PUBLIC_KEY",self.public)]
        for p in self.patches:p.start()
        self.config=self.root/"config/app_update.json";self.config.parent.mkdir()
        self.config.write_text(json.dumps({"schema":1,"enabled":True,"manifest_url":self.base+"/manifest"}),encoding="utf-8")

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2)
        for p in reversed(self.patches):p.stop()

    def check(self,current="2.0.8_alpha"):
        checker=UpdateChecker(current,self.config,public_key=self.public)
        checker.test_code="fixture-code"
        result=[];loop=QEventLoop();timer=QTimer();timer.setSingleShot(True);timer.timeout.connect(loop.quit);timer.start(3000)
        checker.completed.connect(lambda r,m:(result.append(("ok",r)),loop.quit()))
        checker.failed.connect(lambda e,m:(result.append(("error",e)),loop.quit()))
        checker.check(manual=True);loop.exec();timer.stop();checker.cancel()
        self.assertTrue(result,"Network check did not complete")
        return checker,result[0]

    def test_real_two_stage_catalog_and_current_version_history(self):
        checker,result=self.check()
        self.assertEqual(result[0],"ok");self.assertEqual(len(result[1].catalog["history"]),5)
        self.assertEqual(self.calls,["/manifest",self.catalog_path])
        checker,result=self.check("2.0.12_alpha")
        self.assertIsNone(result[1]);self.assertEqual(len(checker.latest.catalog["history"]),5)

    def test_code_only_sent_to_manifest_and_unauthorized_preview_ignored(self):
        checker,result=self.check()
        self.assertEqual(result[0],"ok")
        self.assertEqual(self.headers[0].get("X-WinBox-Test-Code"),"fixture-code")
        self.assertNotIn("X-WinBox-Test-Code",self.headers[1])
        original=UpdateChecker.check
        def without_code(checker,*args,**kwargs):
            checker.test_code=""
            return original(checker,*args,**kwargs)
        self.calls.clear()
        with patch.object(UpdateChecker,"check",without_code):checker,result=self.check()
        self.assertEqual(result,("ok",None));self.assertIsNone(checker.latest)
        self.assertEqual(self.calls,["/manifest"])
        self.bodies["/manifest"]=(204,b"")
        checker,result=self.check();self.assertEqual(result,("ok",None))
        self.bodies["/manifest"]=(403,b"Invalid testing code")
        checker,result=self.check();self.assertEqual(result[0],"error")

    def test_catalog_tampering_stops_update(self):
        self.bodies[self.catalog_path]=self.bodies[self.catalog_path].replace(b"Changes 9",b"Forged 99")
        checker,result=self.check();self.assertEqual(result[0],"error")

    def test_thread_download_fetches_only_changed_file_and_reuses_cache(self):
        (self.root/"WinBox.exe").write_bytes(b"already current application")
        loop=QEventLoop();timer=QTimer();timer.setSingleShot(True);timer.timeout.connect(loop.quit)
        worker=UpdateTransfer(self.root,self.catalog,self.signed,True,channels=self.routes)
        result=[];errors=[];worker.result.connect(result.append);worker.failed.connect(errors.append);worker.finished.connect(loop.quit)
        timer.start(4000);worker.start();loop.exec();timer.stop()
        self.assertTrue(worker.wait(500));self.assertFalse(errors);self.assertEqual(len(result),1)
        self.assertEqual(self.calls,["/blobs/"+self.files[1]["blob_sha256"]+".z"])
        stage=Path(result[0]["stage"]);self.assertEqual((stage/(self.files[1]["sha256"]+".file")).read_bytes(),b"fixed provider")
        self.assertLess(result[0]["download_bytes"],100)
        worker=UpdateTransfer(self.root,self.catalog,self.signed,True,channels=self.routes);worker.run()
        self.assertEqual(len(self.calls),1)


if __name__=="__main__":unittest.main()
