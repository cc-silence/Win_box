"""公共分段降级与 Tor 内核链接的定向回归。"""

import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QCoreApplication
from .range_fallback import annotate_range_failure, single_stream_options, STREAM_FLAG
from .aria2_downloader import Aria2Downloader
from .aria2_poll_worker import Aria2PollWorker


class RangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_network_errors_never_probe(self):
        rpc = MagicMock()
        for code, message in [("1", "connection refused"), ("2", "timeout"), ("6", "network problem")]:
            status = {"status": "error", "gid": "old", "errorCode": code,
                      "errorMessage": message, "totalLength": "123"}
            self.assertNotIn("_winbox_range_incompatible", annotate_range_failure(rpc, status))
        rpc.get_option.assert_not_called()

    def test_explicit_range_failure(self):
        rpc = MagicMock()
        status = {"status": "error", "errorCode": "8"}
        self.assertTrue(annotate_range_failure(rpc, status)["_winbox_range_incompatible"])
        rpc.get_option.assert_not_called()

    def test_generic_abort_requires_real_range_evidence(self):
        rpc = MagicMock()
        rpc.get_option.return_value = {"https-proxy": "http://127.0.0.1:1081", "header": ["Referer: https://example.org/"]}
        rpc.tell_status.return_value = {"files": [{"uris": [{"uri": "https://example.org/a.zip"}]}]}
        status = {"status": "error", "gid": "old", "errorCode": "1",
                  "errorMessage": "Download aborted.", "totalLength": "100"}
        for response_status, content_range, expected in [(200, None, True), (206, "bytes 1-1/100", False), (206, "bytes 1-1/105", True)]:
            response = MagicMock(); response.status = response_status
            response.headers.get.return_value = content_range
            opener = MagicMock(); opener.open.return_value.__enter__.return_value = response
            with patch("modules.download_services.range_fallback.build_opener", return_value=opener):
                result = annotate_range_failure(rpc, status)
            self.assertEqual(bool(result.get("_winbox_range_incompatible")), expected)
            req = opener.open.call_args.args[0]
            self.assertEqual(req.get_header("Range"), "bytes=1-1")
            self.assertEqual(req.get_header("Referer"), "https://example.org/")
        with patch("modules.download_services.range_fallback.build_opener", side_effect=TimeoutError()):
            self.assertNotIn("_winbox_range_incompatible", annotate_range_failure(rpc, status))

    def engine(self):
        engine = Aria2Downloader()
        engine._rpc = MagicMock()
        engine._task_commands = MagicMock()
        engine._task_commands.submit.side_effect = ["original", "stream", "next", "different"]
        engine._load_configured_total_download_limit = lambda: None
        engine._rebalance_task_download_limits = lambda: True
        return engine

    def test_one_downgrade_and_resource_isolation(self):
        e = self.engine(); added = []; failed = []
        e.taskAdded.connect(added.append); e.taskFailed.connect(failed.append)
        task = e.download("https://example.org/a.zip", "sid", "test", "a.zip", "/tmp", max_retries=0)
        event = {"gid": "original", "status": "error", "errorCode": "8",
                 "_winbox_range_incompatible": True}
        e._update_tasks_from_list([event])
        self.assertEqual(task.gid, "stream")
        self.assertIs(e.get_task("sid"), task)
        self.assertEqual(task.options["split"], "1")
        self.assertEqual(task.options["remove-control-file"], "true")
        self.assertEqual(task.retry_count, 0)
        e._update_tasks_from_list([event])  # 旧 GID 不能再次触发
        self.assertEqual(len(added), 2)
        e._update_tasks_from_list([dict(event, gid="stream")])
        self.assertEqual(len(failed), 1)
        same = e.download(task.url, "sid", "test", "a.zip", "/tmp", options={"https-proxy": "http://127.0.0.1:1083"})
        self.assertTrue(same.options[STREAM_FLAG])
        self.assertIn("1083", same.options["https-proxy"])
        e.cancel(same.gid)
        other = e.download("https://example.org/new.zip", "sid", "test", "new.zip", "/tmp")
        self.assertNotIn(STREAM_FLAG, other.options)
        e.stop()

    def test_paused_stream_restarts_instead_of_sending_range(self):
        e = self.engine()
        task = e.download("https://example.org/a.zip", "sid", "test", "a.zip", "/tmp", options=single_stream_options())
        self.assertTrue(e.pause(task.gid))
        task.completed_length = 100
        self.assertTrue(e.resume(task.gid))
        self.assertEqual(task.gid, "stream")
        self.assertEqual(task.completed_length, 0)
        self.assertEqual(task.options["split"], "1")
        e._task_commands.resume.assert_not_called()
        e.stop()

    def test_worker_probes_once_per_gid(self):
        rpc = MagicMock(); rpc.tell_status.return_value = {"gid": "x", "status": "error"}
        w = Aria2PollWorker(rpc); w.set_gids(["x"])
        with patch("modules.download_services.aria2_poll_worker.annotate_range_failure", side_effect=lambda r, s: s) as probe:
            w.poll_once(); w.poll_once()
            self.assertEqual(probe.call_count, 1)
            w.set_gids([])
            self.assertEqual(w._range_checked, set())


class TorTests(unittest.TestCase):
    def test_only_real_stable_bundle_link(self):
        p = next(p for p in (Path(__file__).resolve().parents[2] / "user_scripts/download_link/python").glob("*.py")
                 if "Tor" in p.name and "\u5185\u6838" in p.name)
        spec = importlib.util.spec_from_file_location("tor_bundle_test", p)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        root = "https://dist.torproject.org/torbrowser/"
        html = "".join(
            '<a href="' + root + version + '/tor-expert-bundle-windows-x86_64-' + version + '.tar.gz">Download</a>'
            for version in ("15.0.9", "15.0.25", "16.0a14")
        )
        self.assertEqual(module.parse_bundle(html)[0], "15.0.25")
        with self.assertRaises(ValueError):
            module.parse_bundle(html.replace("dist.torproject.org", "wrong.example"))


if __name__ == "__main__":
    unittest.main()
