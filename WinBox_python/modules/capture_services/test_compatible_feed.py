"""兼容包源读取分类回归，网络与设备均使用替身。"""
import unittest
import tempfile
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from .openwrt.signal_package_feed import DeviceProfile, fetch_index
from .openwrt.compatible_tool import CompatibleToolInstaller

INDEX = b"Package: lua\nVersion: 1\nFilename: lua_1_test.ipk\nSize: 10\nSHA256sum: " + b"a"*64 + b"\n\n"


class FeedTests(unittest.TestCase):
    def test_partial_source_cannot_be_claimed_absent(self):
        fetch=Mock(side_effect=RuntimeError("fixture network failure"))
        with self.assertRaisesRegex(RuntimeError,"无法判断兼容包是否存在"):
            fetch_index(DeviceProfile("24.10.6","test"),fetch,feeds=("packages",),require_complete=True)
        self.assertEqual(fetch.call_count,2)

    def test_only_relevant_feed_is_read(self):
        fetch=Mock(return_value=INDEX)
        result=fetch_index(DeviceProfile("24.10.6","test"),fetch,feeds=("packages",),require_complete=True)
        self.assertIn("lua",result)
        fetch.assert_called_once()
        self.assertIn("/packages/test/packages/Packages",fetch.call_args.args[0])

    def test_bad_index_or_encoding_refused(self):
        for raw in (b"<html>error</html>",b"\xff",b""):
            with self.assertRaises(RuntimeError):
                fetch_index(DeviceProfile("24.10.6","test"),Mock(return_value=raw),feeds=("packages",),require_complete=True)

    def test_cancel_during_fetch_is_not_swallowed(self):
        event=Event()
        def fetch(*args,**kwargs):
            event.set()
            raise RuntimeError("cancel")
        with self.assertRaisesRegex(RuntimeError,"已取消"):
            fetch_index(DeviceProfile("24.10.6","test"),fetch,event,feeds=("packages",),require_complete=True)

    def test_existing_partial_merge_remains_compatible(self):
        def fetch(url,**kwargs):
            if "/base/" in url:return INDEX
            raise RuntimeError("unavailable")
        self.assertIn("lua",fetch_index(DeviceProfile("24.10.6","test"),fetch))

    def test_tilde_version_filename_is_accepted(self):
        from .openwrt.signal_package_feed import parse_packages_index, is_safe_filename
        raw=("Package: libuci-lua\nVersion: 2025.01.20~16ff0bad-r1\n"
             "Filename: libuci-lua_2025.01.20~16ff0bad-r1_aarch64_cortex-a53.ipk\n"
             "Size: 8305\nSHA256sum: " + "a"*64 + "\n\n")
        parsed=parse_packages_index(raw,"https://example/releases/24.10.5/packages/aarch64_cortex-a53/base/Packages")
        self.assertIn("libuci-lua",parsed)
        self.assertTrue(is_safe_filename("libuci-lua_2025.01.20~16ff0bad-r1_aarch64_cortex-a53.ipk"))

    def test_fetch_plans_try_proxy_first_then_direct(self):
        from .openwrt import signal_package_feed as feed
        with patch.object(feed,"_proxy_candidates",return_value=["http://127.0.0.1:1081/"]):
            plans=feed._attempt_plans()
        self.assertEqual(plans[0][0],"http://127.0.0.1:1081/")
        self.assertEqual(plans[-1][0],"直连")

    def test_fetch_bytes_falls_back_to_direct_after_proxy_failure(self):
        from .openwrt import signal_package_feed as feed
        attempts=[]
        class Response:
            def __init__(self):self._done=False
            def __enter__(self):return self
            def __exit__(self,*exc):return False
            def read(self,size):
                if self._done:return b""
                self._done=True;return b"payload"
        class Opener:
            def open(self,request,timeout=None):
                attempts.append(1)
                if len(attempts)==1:raise OSError("proxy blocked")
                return Response()
        with patch.object(feed,"_attempt_plans",return_value=[("proxy",object()),("直连",object())]), \
                patch.object(feed.urllib.request,"build_opener",return_value=Opener()):
            self.assertEqual(feed.fetch_bytes("http://example/"),b"payload")
        self.assertEqual(len(attempts),2)

    def test_no_proxy_configuration_still_allows_direct(self):
        from .openwrt import signal_package_feed as feed
        with patch.object(feed, "_proxy_candidates", return_value=[]):
            plans = feed._attempt_plans()
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0][1].proxies, {})

    def test_all_configured_proxies_precede_direct(self):
        from .openwrt import signal_package_feed as feed
        proxies = ["http://127.0.0.1:1081/", "http://127.0.0.1:1082/", "http://127.0.0.1:1083/"]
        with patch.object(feed, "_proxy_candidates", return_value=proxies):
            plans = feed._attempt_plans()
        self.assertEqual([label for label, handler in plans[:-1]], proxies)
        self.assertEqual(plans[-1][1].proxies, {})

    def test_download_requires_complete_source(self):
        from .openwrt import signal_package_feed as feed
        with patch.object(feed,"fetch_index",return_value={}) as index, \
                patch.object(feed,"resolve_closure",return_value=[]):
            with tempfile.TemporaryDirectory() as folder:
                paths=feed.download_profile_packages(
                    feed.DeviceProfile("24.10.5","aarch64_cortex-a53"),set(),folder)
        self.assertEqual(paths,[])
        self.assertTrue(index.call_args.kwargs.get("require_complete"))


class ClassificationTests(unittest.TestCase):
    def setUp(self):
        self.backend=NS(snapshot=NS(device=NS(version="23.05.5",package_architecture="test",package_manager="opkg")),
                        ssh_client=NS(_client=object(),host_fingerprint="fixture"))
        self.installer=CompatibleToolInstaller(self.backend)
        self.installer.candidate=("stale",)

    def test_source_error_clears_previous_candidate(self):
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_index",side_effect=RuntimeError("source failed")):
            with self.assertRaisesRegex(RuntimeError,"source failed"):self.installer.check(Event())
        self.assertIsNone(self.installer.candidate)

    def test_available_unadapted_version_is_shown(self):
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_index",return_value={"hcxdumptool":NS(version="6.2.7-1")}):
            with self.assertRaisesRegex(RuntimeError,"6.2.7-1") as caught:self.installer.check(Event())
        self.assertIn("尚未适配",str(caught.exception))
        self.assertIn("23.05.5",str(caught.exception))
        self.assertIsNone(self.installer.candidate)

    def test_complete_source_without_tool_says_not_found(self):
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_index",return_value={"lua":NS(version="1")}):
            with self.assertRaisesRegex(RuntimeError,"未找到 hcxdumptool"):self.installer.check(Event())


if __name__=="__main__":unittest.main()
