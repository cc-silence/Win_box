"""直连下载容错策略及隔离 aria2 本地传输回归，不访问外网。"""

from collections import defaultdict
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QCoreApplication

from modules.download_services.aria2_downloader import Aria2Downloader
from modules.download_services.aria2_rpc_client import Aria2RpcClient
from modules.network_policy import NetworkChannel, env_for_channel
from .download_operations import DownloadOperationsCoordinator


def transfer_options(mode="direct"):
    """从真实公共入口获取参数，不读写用户配置。"""
    page = SimpleNamespace(config_manager=None, _check_results={})
    coordinator = DownloadOperationsCoordinator.__new__(DownloadOperationsCoordinator)
    coordinator._page = page
    row = {"id": "sid", "node": {"download_mode": mode}}
    channel = NetworkChannel(mode, mode, "http://127.0.0.1:9999" if mode != "direct" else "")
    with patch("modules.main_pages.download.download_operations.active_network_channel", return_value=channel):
        return coordinator._aria2_proxy_options(row)


class DirectPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_effective_direct_and_proxy_options(self):
        direct = transfer_options()
        for key, value in {"connect-timeout": "10", "timeout": "60", "max-tries": "3",
                           "retry-wait": "5", "lowest-speed-limit": "0"}.items():
            self.assertEqual(direct[key], value)
        self.assertFalse(any("proxy" in key for key in direct))
        self.assertNotIn("continue", direct)
        proxy = transfer_options("primary_proxy")
        self.assertEqual(proxy["http-proxy"], "http://127.0.0.1:9999")
        for key in ("max-tries", "retry-wait", "lowest-speed-limit"):
            self.assertNotIn(key, proxy)

    def test_single_multi_manual_retry_share_policy_without_outer_retries(self):
        with tempfile.TemporaryDirectory() as directory:
            page = MagicMock()
            page.config_manager = None
            page._check_results = {"sid": {"download_url": "http://127.0.0.1/file", "filename": "a.bin"}}
            row = {"id": "sid", "node": {"name": "test", "download_mode": "direct"}}
            page.row_by_id = {"sid": row}
            page._download_tasks = {}
            page.state_manager.load.return_value = {}
            page.download_service.download.return_value = SimpleNamespace(gid="gid")
            coordinator = DownloadOperationsCoordinator(page)
            coordinator._software_download_dir = lambda _: Path(directory)
            coordinator.download_single("sid")
            single = page.download_service.download.call_args.kwargs
            page.download_service.download.reset_mock()
            coordinator.download_single("sid")  # Manual retry uses the same public entry.
            retry = page.download_service.download.call_args.kwargs
            row.update(_multi_downloads=[{"url": "http://127.0.0.1/other", "filename": "b.bin"}],
                       _multi_download_index=0)
            coordinator._start_multi_download_file("sid", row)
            multi = page.download_service.download.call_args.kwargs
            for call in (single, retry, multi):
                self.assertEqual(call["options"], transfer_options())
                self.assertEqual(call["max_retries"], 0)
            self.assertFalse(coordinator._try_next_network_channel(SimpleNamespace(), row))


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False


class LocalTransferTests(unittest.TestCase):
    """使用随机端口和临时目录验证真实引擎，不接触用户下载进程。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])
        cls.temp = tempfile.TemporaryDirectory(prefix="winbox-direct-test-")
        cls.root = Path(cls.temp.name)
        cls.requests = defaultdict(list)
        cls.lock = threading.Lock()
        cls.stop_event = threading.Event()
        cls.payload = bytes(range(256)) * 16384
        cls.slow_payload = b"slow data\n" * 1200
        cls.server = _Server(("127.0.0.1", 0), cls.handler())
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        exe = Path(__file__).resolve().parents[3] / "bin/aria2/aria2c.exe"
        cls.output = (cls.root / "aria2.log").open("wb")
        cls.process = subprocess.Popen(
            [str(exe), "--no-conf=true", "--enable-rpc=true", "--rpc-listen-all=false",
             f"--rpc-listen-port={port}", "--rpc-secret=local-test", "--split=1",
             "--max-connection-per-server=1", "--max-concurrent-downloads=8",
             "--file-allocation=none", "--continue=true", "--auto-file-renaming=false",
             "--allow-overwrite=false", "--summary-interval=0", "--console-log-level=warn"],
            cwd=cls.root, env=env_for_channel(NetworkChannel("direct", "direct")),
            stdout=cls.output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        cls.rpc = Aria2RpcClient(port=port, secret="local-test")
        deadline = time.monotonic() + 12
        while True:
            try:
                cls.rpc.get_version()
                break
            except ConnectionError:
                if cls.process.poll() is not None or time.monotonic() > deadline:
                    cls.process.kill(); cls.process.wait(timeout=5)
                    cls.output.close(); cls.server.shutdown(); cls.server.server_close()
                    cls.temp.cleanup()
                    raise RuntimeError("Isolated aria2 did not become ready")
                time.sleep(0.1)
        cls.engine = Aria2Downloader()
        cls.engine._rpc = cls.rpc
        cls.engine._load_configured_total_download_limit = lambda: None
        cls.engine._rebalance_task_download_limits = lambda: True

    @classmethod
    def handler(cls):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_GET(self):
                key = self.path.strip("/")
                value = self.headers.get("Range", "")
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", value)
                start = int(match[1]) if match else 0
                with cls.lock:
                    cls.requests[key].append((time.monotonic(), start))
                    count = len(cls.requests[key])
                if key.startswith("fail"):
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                payload = cls.slow_payload if key == "slow" else cls.payload
                end = min(int(match[2]), len(payload)-1) if match and match[2] else len(payload)-1
                self.send_response(206 if match else 200)
                self.send_header("Content-Length", str(end-start+1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Connection", "close")
                if match:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.end_headers()
                try:
                    if key == "drop" and count == 1:
                        self.wfile.write(payload[:1572864]); self.wfile.flush()
                        self.connection.shutdown(socket.SHUT_RDWR)
                        return
                    if key == "stall":
                        self.wfile.write(payload[start:start+1048576]); self.wfile.flush()
                        if cls.stop_event.wait(25):
                            return
                        start += 1048576
                    chunk_size = 128 if key == "slow" else 65536
                    delay = 0.25 if key == "slow" else 0.05 if key in ("pause", "cancel") else 0
                    for pos in range(start, end+1, chunk_size):
                        self.wfile.write(payload[pos:min(end+1,pos+chunk_size)]); self.wfile.flush()
                        if delay and cls.stop_event.wait(delay):
                            return
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
        return Handler

    @classmethod
    def tearDownClass(cls):
        cls.stop_event.set()
        cls.engine._rpc = None
        cls.engine.stop()
        try:
            cls.rpc.force_shutdown()
        except (ConnectionError, RuntimeError):
            pass
        try:
            cls.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.process.kill(); cls.process.wait(timeout=5)
        cls.output.close()
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(timeout=2)
        cls.temp.cleanup()

    def start_task(self, key):
        task = self.engine.download(
            f"http://127.0.0.1:{self.server.server_port}/{key}", key, key,
            filename=key+".bin", save_dir=self.root, options=transfer_options(), max_retries=0)
        self.assertIsNotNone(task.gid)
        return task

    def wait_task(self, task, predicate, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            status = self.rpc.tell_status(task.gid)
            self.engine._update_tasks_from_list([status])
            if predicate(status):
                return status
            time.sleep(0.1)
        self.fail(f"Timed out waiting for {task.software_id}: {status}")

    def verify_file(self, task, payload):
        self.assertEqual(hashlib.sha256((self.root/task.filename).read_bytes()).digest(),
                         hashlib.sha256(payload).digest())
        self.assertFalse((self.root/(task.filename+".aria2")).exists())

    def test_slow_stall_disconnect_and_bounded_failure(self):
        tasks = {key: self.start_task(key) for key in ("slow", "stall", "drop", "fail")}
        original_gid = {key: task.gid for key, task in tasks.items()}
        for key, task in tasks.items():
            expected = "error" if key == "fail" else "complete"
            status = self.wait_task(task, lambda s: s["status"] in ("complete", "error"), 55)
            self.assertEqual(status["status"], expected, status)
            self.assertEqual(task.gid, original_gid[key])
            self.assertEqual(task.retry_count, 0)
            self.assertEqual(task.max_retries, 0)
            effective = self.rpc.get_option(task.gid)
            for option in ("connect-timeout", "timeout", "max-tries", "retry-wait", "lowest-speed-limit"):
                self.assertEqual(effective[option], transfer_options()[option])
            if expected == "complete":
                self.verify_file(task, self.slow_payload if key == "slow" else self.payload)
        self.assertEqual(len(self.requests["fail"]), 3)
        times = [t for t, _ in self.requests["fail"]]
        self.assertTrue(all(b-a >= 4.5 for a,b in zip(times,times[1:])), times)
        self.assertTrue(any(offset > 0 for _,offset in self.requests["drop"]), self.requests["drop"])
        self.assertEqual(len(self.requests["stall"]), 1)

    def test_pause_resume_and_cancel_interrupt_transfer(self):
        task = self.start_task("pause")
        self.wait_task(task, lambda s: int(s["completedLength"]) >= 1048576, 10)
        self.assertTrue(self.engine.pause(task.gid))
        self.wait_task(task, lambda s: s["status"] == "paused", 4)
        before = int(self.rpc.tell_status(task.gid)["completedLength"])
        time.sleep(0.5)
        self.assertEqual(int(self.rpc.tell_status(task.gid)["completedLength"]), before)
        self.assertTrue(self.engine.resume(task.gid))
        status = self.wait_task(task, lambda s: s["status"] in ("complete", "error"), 12)
        self.assertEqual(status["status"], "complete", status)
        self.verify_file(task, self.payload)
        cancel = self.start_task("cancel")
        self.wait_task(cancel, lambda s: int(s["completedLength"]) > 0, 5)
        self.assertTrue(self.engine.cancel(cancel.gid))
        self.assertIsNone(self.engine.get_task(cancel.software_id))
        self.assertEqual(self.rpc.tell_status(cancel.gid)["status"], "removed")

    def test_cancel_interrupts_retry_wait(self):
        task = self.start_task("fail_cancel")
        deadline = time.monotonic()+4
        while not self.requests["fail_cancel"] and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.requests["fail_cancel"])
        self.assertTrue(self.engine.cancel(task.gid))
        time.sleep(5.5)
        self.assertEqual(len(self.requests["fail_cancel"]), 1)
        self.assertEqual(self.rpc.tell_status(task.gid)["status"], "removed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
