"""持久安装、原子记录和重新登录恢复的离线回归。"""
import json
import stat
import unittest
from threading import Event
from unittest.mock import Mock, patch
from . import test_router_management as fixtures
from .openwrt.compatible_tool import CompatibleToolInstaller
from .openwrt.compatible_store import ROOT, MANIFEST

MODULE = "modules.capture_services.openwrt.compatible_tool"


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        fixture=fixtures.InstallationEdges()
        fixture.setUp()
        self.fixture=fixture
        self.ssh=fixture.ssh
        self.backend=fixture.backend
        self.installer=fixture.installer
        self.capability=Mock(version="6.3.5")

    def install(self):
        with patch(MODULE+".fetch_bytes",return_value=self.fixture.blob), patch(
                MODULE+".read_hcx_capabilities",return_value=self.capability):
            return self.installer.install(Event())

    def restore(self):
        with patch(MODULE+".read_hcx_capabilities",return_value=self.capability):
            return CompatibleToolInstaller(self.backend).restore(self.backend.snapshot.device,Event())

    def test_reboot_connection_restores_without_downloading(self):
        result=self.install()
        self.ssh._client=object()
        self.backend.pmkid_capture.tool_selection=None
        with patch(MODULE+".fetch_bytes") as fetch:
            self.assertTrue(self.restore())
            fetch.assert_not_called()
        self.assertEqual(self.backend.pmkid_capture.tool_selection,(self.ssh._client,result["path"]))
        self.assertEqual(self.ssh.fs.files["/old"],b"original")

    def test_repeat_install_rechecks_without_download(self):
        first=self.install()
        with patch(MODULE+".fetch_bytes") as fetch, patch(MODULE+".read_hcx_capabilities",return_value=self.capability):
            second=self.installer.install(Event())
        fetch.assert_not_called()
        self.assertEqual(first["path"],second["path"])

    def test_reset_choice_survives_reconnect_and_keeps_files(self):
        result=self.install()
        self.installer.reset(Event())
        self.ssh._client=object()
        self.assertFalse(self.restore())
        self.assertIsNone(self.backend.pmkid_capture.tool_selection)
        self.assertIn(result["path"],self.ssh.fs.files)
        self.assertFalse(json.loads(self.ssh.fs.files[MANIFEST])["enabled"])

    def test_changed_firmware_preserves_original(self):
        self.install()
        self.backend.snapshot.device.version="24.10.6"
        with self.assertRaises(ValueError):
            self.restore()
        self.assertIsNone(self.backend.pmkid_capture.tool_selection)
        self.assertEqual(self.ssh.fs.files["/old"],b"original")

    def test_changed_binary_is_not_executed(self):
        result=self.install()
        self.ssh.fs.files[result["path"]]=b"malicious"
        with patch(MODULE+".read_hcx_capabilities") as read:
            with self.assertRaises(ValueError):
                CompatibleToolInstaller(self.backend).restore(self.backend.snapshot.device,Event())
        read.assert_not_called()
        self.assertIsNone(self.backend.pmkid_capture.tool_selection)

    def test_traversal_record_rejected(self):
        self.install()
        record=json.loads(self.ssh.fs.files[MANIFEST])
        record["directory"]="../outside"
        self.ssh.fs.files[MANIFEST]=json.dumps(record).encode()
        with self.assertRaises(ValueError):
            self.restore()

    def test_writable_directory_rejected(self):
        result=self.install()
        folder=result["path"].rsplit("/",1)[0]
        self.ssh.fs.modes[folder]=0o777
        with self.assertRaises(ValueError):
            self.restore()

    def test_missing_record_does_not_create_store(self):
        self.assertFalse(self.restore())
        self.assertFalse(self.ssh.fs.dirs)
        self.assertNotIn(MANIFEST,self.ssh.fs.files)

    def test_failed_atomic_publish_preserves_previous_install(self):
        first=self.install()
        previous=self.ssh.fs.files[MANIFEST]
        self.backend.pmkid_capture.tool_selection=None
        from dataclasses import replace
        old=self.installer.candidate
        self.installer.candidate=(replace(old[0],release="24.10.6"),)+old[1:]
        self.ssh.fs.posix_rename=Mock(side_effect=OSError("rename unsupported"))
        with self.assertRaises(OSError):
            self.install()
        self.assertEqual(self.ssh.fs.files[MANIFEST],previous)
        self.assertIn(first["path"],self.ssh.fs.files)
        self.assertEqual(len(self.ssh.fs.files),3)

    def test_cancel_does_not_replace_previous_record(self):
        self.install()
        previous=dict(self.ssh.fs.files)
        event=Event()
        event.set()
        with self.assertRaises(InterruptedError):
            self.installer.reset(event)
        self.assertEqual(self.ssh.fs.files,previous)

    def test_unknown_version_is_not_executed(self):
        self.install()
        record=json.loads(self.ssh.fs.files[MANIFEST]);record["version"]="9.9.9"
        self.ssh.fs.files[MANIFEST]=json.dumps(record).encode()
        with patch(MODULE+".read_hcx_capabilities") as read:
            with self.assertRaises(ValueError):
                CompatibleToolInstaller(self.backend).restore(self.backend.snapshot.device,Event())
        read.assert_not_called()

    def test_connection_change_during_restore_never_selects_tool(self):
        self.install()
        self.backend.pmkid_capture.tool_selection=None
        def inspect(*args,**kwargs):
            self.ssh._client=object()
            return self.capability
        with patch(MODULE+".read_hcx_capabilities",side_effect=inspect):
            with self.assertRaises(InterruptedError):
                CompatibleToolInstaller(self.backend).restore(self.backend.snapshot.device,Event())
        self.assertIsNone(self.backend.pmkid_capture.tool_selection)

    def test_reenable_saved_tool_does_not_duplicate_files(self):
        first=self.install()
        self.installer.reset(Event())
        with patch(MODULE+".fetch_bytes") as fetch, patch(MODULE+".read_hcx_capabilities",return_value=self.capability):
            second=self.installer.install(Event())
        fetch.assert_not_called()
        self.assertEqual(first["path"],second["path"])
        self.assertEqual(len(self.ssh.fs.files),3)
        self.assertTrue(json.loads(self.ssh.fs.files[MANIFEST])["enabled"])

    def test_symlink_binary_is_not_executed(self):
        result=self.install()
        old=self.ssh.fs.lstat
        def inspect(path):
            info=old(path)
            if path==result["path"]:
                info.st_mode=stat.S_IFLNK|0o777
            return info
        self.ssh.fs.lstat=inspect
        with self.assertRaises(ValueError):
            self.restore()

    def test_oversized_record_is_rejected(self):
        self.install()
        self.ssh.fs.files[MANIFEST]=b"x"*4097
        with self.assertRaises(ValueError):
            self.restore()

    def test_reset_publish_failure_keeps_previous_selection(self):
        result=self.install()
        previous=self.ssh.fs.files[MANIFEST]
        self.ssh.fs.posix_rename=Mock(side_effect=OSError("write failed"))
        with self.assertRaises(OSError):
            self.installer.reset(Event())
        self.assertEqual(self.ssh.fs.files[MANIFEST],previous)
        self.assertEqual(self.backend.pmkid_capture.tool_selection,(self.ssh._client,result["path"]))

    def test_login_restores_existing_store_in_background_connect(self):
        from types import SimpleNamespace as NS
        from .backends.openwrt_backend import OpenWrtCaptureBackend
        from .openwrt.models import OpenWrtDeviceInfo,DependencyInfo,DependencyState
        result=self.install()
        self.ssh._client=object()
        backend=OpenWrtCaptureBackend()
        backend.ssh_client=self.ssh
        backend.command_runner=self.fixture.runner
        self.ssh.configure=Mock()
        self.ssh.connect=Mock(return_value=NS(fingerprint="test",key_type="fixture"))
        backend.validate_settings=Mock(return_value=dict(host="fixture",port=22,user="root"))
        backend.reconnect_cleanup=Mock()
        backend.reconnect_cleanup.recover.return_value=""
        backend.device_probe=Mock()
        backend.device_probe.probe.return_value=OpenWrtDeviceInfo(version="23.05.5",
            package_architecture="test",package_manager="opkg")
        backend.dependency_manager=Mock()
        backend.dependency_manager.check_sftp.return_value=DependencyInfo("sftp","sftp",DependencyState.READY)
        backend.dependency_manager.check.return_value=()
        backend.offline_packages=Mock()
        backend.offline_packages.match_device.return_value=NS(matched=True)
        backend.radio_session=Mock()
        backend.radio_session.reap_stale_monitors.return_value=0
        backend.process_manager=Mock()
        backend.process_manager.reap_stale_processes.return_value=0
        backend._recycle_remote_residuals=Mock(return_value="")
        backend._recover_crashed_takeovers=Mock(return_value="")
        with patch(MODULE+".read_hcx_capabilities",return_value=self.capability):
            connected=backend.connect({},"fixture",cancel_event=Event())
        self.assertEqual(connected.status,"connected")
        self.assertEqual(backend.pmkid_capture.tool_selection,(self.ssh._client,result["path"]))
