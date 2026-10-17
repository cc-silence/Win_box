"""依赖下载的短超时、任务内复用与取消回归；不连网。"""
import unittest
from threading import Event
from unittest.mock import patch
from .openwrt import signal_package_feed as feed


class Response:
    def __init__(self, payload=b"ok"):
        self.payload = payload
        self.closed = False
    def __enter__(self): return self
    def __exit__(self, *args): self.closed = True
    def read(self, size):
        value, self.payload = self.payload, b""
        return value


class DownloadRouteTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.failed = {"direct"}
        self.direct, self.proxy = object(), object()
        self.plans = patch.object(feed, "_attempt_plans", return_value=[
            ("direct", self.direct), ("proxy", self.proxy)])
        self.openers = patch.object(feed.urllib.request, "build_opener", side_effect=self.opener)
        self.plans.start()
        self.openers.start()
        self.addCleanup(self.plans.stop)
        self.addCleanup(self.openers.stop)

    def opener(self, handler):
        route = "direct" if handler is self.direct else "proxy"
        owner = self
        class Opener:
            def open(self, request, timeout):
                owner.calls.append((route, timeout))
                if route in owner.failed: raise TimeoutError("fixture timeout")
                return Response()
        return Opener()

    def test_reuse_successful_route_and_reset_after_task(self):
        with feed.download_session():
            for _ in range(3):
                self.assertEqual(feed.fetch_bytes("https://example/"), b"ok")
        self.assertEqual([route for route, _ in self.calls], ["direct", "proxy", "proxy", "proxy"])
        feed.fetch_bytes("https://example/")
        self.assertEqual([route for route, _ in self.calls[-2:]], ["direct", "proxy"])

    def test_preferred_route_failure_falls_back(self):
        with feed.download_session():
            feed.fetch_bytes("https://example/")
            self.failed = {"proxy"}
            feed.fetch_bytes("https://example/")
            feed.fetch_bytes("https://example/")
        self.assertEqual([route for route, _ in self.calls], ["direct", "proxy", "proxy", "direct", "direct"])

    def test_attempt_wait_is_short_and_respects_smaller_budget(self):
        feed.fetch_bytes("https://example/", timeout=120)
        self.assertTrue(all(0 < timeout <= 5 for _, timeout in self.calls))
        self.calls.clear()
        feed.fetch_bytes("https://example/", timeout=0.5)
        self.assertTrue(all(0 < timeout <= 0.5 for _, timeout in self.calls))

    def test_cancellation_never_starts_another_route(self):
        cancel = Event()
        cancel.set()
        with self.assertRaises(RuntimeError):
            feed.fetch_bytes("https://example/", cancel_event=cancel)
        self.assertEqual(self.calls, [])

    def test_zero_budget_does_not_connect(self):
        with self.assertRaises(RuntimeError): feed.fetch_bytes("https://example/", timeout=0)
        self.assertEqual(self.calls, [])

    def test_failure_progress_contains_no_proxy_address(self):
        messages = []
        with feed.download_session(lambda text, level: messages.append(text)):
            feed.fetch_bytes("https://example/")
        self.assertEqual(len(messages), 1)
        self.assertNotIn("http", messages[0])

    def test_install_transaction_owns_route_lifetime(self):
        @feed.offline_cache_transaction(lambda result: False)
        def install(message=None):
            feed.fetch_bytes("https://example/one")
            feed.fetch_bytes("https://example/two")
        install()
        install()
        self.assertEqual([route for route, _ in self.calls], ["direct", "proxy", "proxy"] * 2)

    def test_index_requests_share_a_route(self):
        index = b"Package: tmux\nFilename: tmux_1_test.ipk\nSize: 2\nSHA256sum: " + b"a" * 64 + b"\n\n"
        original = self.opener
        def opener(handler):
            inner = original(handler)
            class Opener:
                def open(self, request, timeout):
                    inner.open(request, timeout)
                    return Response(index)
            return Opener()
        with patch.object(feed.urllib.request, "build_opener", side_effect=opener):
            result = feed.fetch_index(feed.DeviceProfile("24.10.5", "test"), require_complete=True)
        self.assertIn("tmux", result)
        self.assertEqual([route for route, _ in self.calls], ["direct", "proxy", "proxy", "proxy"])

    def test_failed_task_releases_session(self):
        with self.assertRaises(ValueError):
            with feed.download_session():
                feed.fetch_bytes("https://example/")
                raise ValueError("fixture")
        self.assertIsNone(feed._download_state.get())

    def test_response_closed_on_deadline_or_cancel(self):
        response = Response()
        with patch.object(feed.urllib.request, "build_opener") as build:
            build.return_value.open.return_value = response
            with patch.object(feed.time, "monotonic", side_effect=[0, 0, 61, 61]):
                with self.assertRaises(RuntimeError): feed.fetch_bytes("https://example/")
        self.assertTrue(response.closed)

    def test_refused_proxy_is_not_retried_until_next_task(self):
        calls=[]
        class Opener:
            def open(self,request,timeout):
                calls.append(1)
                raise ConnectionRefusedError(10061, 'fixture')
        with patch.object(feed, '_attempt_plans', return_value=[('http://127.0.0.1:1083', object())]), \
                patch.object(feed.urllib.request,'build_opener',return_value=Opener()):
            with feed.download_session():
                for url in ('https://example/one','https://mirror/two'):
                    with self.assertRaisesRegex(RuntimeError,'127.0.0.1:1083'):
                        feed.fetch_bytes(url)
            self.assertEqual(len(calls),1)
            with self.assertRaises(RuntimeError):feed.fetch_bytes('https://example/one')
            self.assertEqual(len(calls),2)

    def test_direct_failures_do_not_disable_another_host(self):
        calls=[]
        class Opener:
            def open(self,request,timeout):
                calls.append(request.full_url)
                if 'blocked' in request.full_url:raise PermissionError(10013,'fixture')
                return Response()
        with patch.object(feed,'_attempt_plans',return_value=[('\u76f4\u8fde',object())]), \
                patch.object(feed.urllib.request,'build_opener',return_value=Opener()):
            with feed.download_session():
                with self.assertRaises(RuntimeError):feed.fetch_bytes('https://blocked/one')
                self.assertEqual(feed.fetch_bytes('https://working/two'),b'ok')
            self.assertEqual(len(calls),2)

    def test_failure_diagnostic_hides_proxy_credentials(self):
        route=feed._route_description('http://privateuser:secret@127.0.0.1:1083','https://example/')
        self.assertIn('127.0.0.1:1083',route)
        self.assertNotIn('secret',route)
        self.assertNotIn('privateuser',route)
        self.assertIn('10013',str(PermissionError(10013,'fixture')))

    def test_timeout_remains_retryable_for_other_mirrors(self):
        self.failed={'direct','proxy'}
        with feed.download_session():
            for _ in range(2):
                with self.assertRaises(RuntimeError):feed.fetch_bytes('https://example/')
        self.assertEqual(len(self.calls),4)


if __name__ == "__main__": unittest.main()
