"""安装空间核算的离线回归，不连接设备。"""
import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from modules.capture_services.openwrt.package_space import (
    planned_packages, parse_opkg_sizes, parse_apk_sizes, required_kb, ipk_installed_size, check_plan_space,
)
from modules.capture_services.openwrt.package_manager import PackageManager
from modules.capture_services.openwrt.signal_manager import SignalError


class PackageSpaceTests(unittest.TestCase):
    """完整依赖体积必须可确认，不能以固定门槛或压缩体积代替。"""
    def test_opkg_counts_only_new_packages_and_exact_versions(self):
        plan = "Installing root (1) to root...\nInstalling libdep (2) to root...\n"
        names = planned_packages("opkg", plan)
        sizes = parse_opkg_sizes("Package: root\nVersion: 1\nInstalled-Size: 102400\n\nPackage: libdep\nVersion: 2\nInstalled-Size: 20480\n", names)
        self.assertEqual(sum(sizes), 122880)
        self.assertEqual(required_kb(sizes), 260)

    def test_missing_size_or_version_is_rejected(self):
        for data in ("Package: root\nVersion: 1\n", "Package: root\nVersion: 2\nInstalled-Size: 100\n"):
            with self.assertRaises(SignalError):
                parse_opkg_sizes(data, {"root": "1"})

    def test_apk_exact_versions_and_native_units(self):
        sizes = parse_apk_sizes("wpa-cli-2.11-r1 installed size:\n68 KiB\n\nlibdep-1-r0 installed size:\n2048\n", {"wpa-cli": "2.11-r1", "libdep": "1-r0"})
        self.assertEqual(sizes, (69632, 2048))

    def test_complete_plan_is_checked_before_install(self):
        manager = Mock()
        manager._execute_stage.return_value = "Package: root\nVersion: 1\nInstalled-Size: 100000\n\nPackage: libdep\nVersion: 2\nInstalled-Size: 100000\n"
        manager._preflight.side_effect = SignalError("environment", "Insufficient space")
        with self.assertRaises(SignalError):
            check_plan_space(manager, PackageManager("opkg"), "Installing root (1) to root...\nInstalling libdep (2) to root...", None)
        self.assertEqual(manager._preflight.call_args.args[0], required_kb((100000, 100000)))

    def test_offline_ipk_uses_unpacked_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            control = io.BytesIO()
            with tarfile.open(fileobj=control, mode="w:gz") as tar:
                raw = b"Package: small\nVersion: 1\nInstalled-Size: 307200\n"
                entry = tarfile.TarInfo("./control"); entry.size = len(raw)
                tar.addfile(entry, io.BytesIO(raw))
            path = Path(folder) / "small.ipk"
            with tarfile.open(path, mode="w:gz") as tar:
                raw = control.getvalue()
                entry = tarfile.TarInfo("./control.tar.gz"); entry.size = len(raw)
                tar.addfile(entry, io.BytesIO(raw))
            self.assertLess(path.stat().st_size, 1024)
            self.assertEqual(ipk_installed_size(path), 307200)
            self.assertGreater(required_kb((ipk_installed_size(path),)), 300)

    def test_invalid_offline_archive_stops_before_upload(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.ipk"; path.write_bytes(b"invalid")
            with self.assertRaises(SignalError):
                ipk_installed_size(path)
