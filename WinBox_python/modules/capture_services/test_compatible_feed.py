"""兼容包源读取分类回归，网络与设备均使用替身。"""
import unittest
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
