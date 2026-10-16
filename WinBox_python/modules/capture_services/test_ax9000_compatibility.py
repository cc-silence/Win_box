"""AX9000 型四射频及 OpenWrt 24.10 回归，仅使用模拟输出。"""

import json
import unittest
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
from modules.capture_services.openwrt.command_runner import RemoteCommandResult
from modules.capture_services.openwrt.device_probe import OpenWrtDeviceProbe
from modules.capture_services.openwrt.radio_identity import radio_phy_mapping, status_radio_ifnames
from modules.capture_services.openwrt.radio_policy import phy_supports_channel
from modules.capture_services.openwrt.radio_takeover import OpenWrtRadioTakeover, RadioTakeoverRecord
from modules.capture_services.openwrt.compatible_tool import CompatibleToolInstaller
from modules.capture_services.openwrt.hcx_filter import capture_filter, filter_text
from modules.capture_services.test_hcx_capabilities import HELP_634, response

# Configuration numbering deliberately differs from hardware numbering.
STATUS = {f"radio{r}": {"interfaces": [{"ifname": f"ap{p}"}]}
          for r, p in enumerate((2, 0, 3, 1))}
IW = "".join(f"phy#{p}\n Interface ap{p}\n  channel {c} (5000 MHz)\n"
             for p, c in enumerate((36, 6, 149, 1)))
UCI = "".join(f"wireless.radio{r}=wifi-device\nwireless.radio{r}.band='{band}'\n"
              for r, band in enumerate(("5g", "5g", "2g", "2g")))
WIRELESS = UCI + "__WINBOX_SNAP_WIFISTATUS__\n" + json.dumps(STATUS) + "\n__WINBOX_IWDEV__\n" + IW


class IdentityTests(unittest.TestCase):
    def test_four_radios_display_actual_interfaces_and_channels(self):
        device = OpenWrtDeviceProbe._parse("", WIRELESS, "", ("phy0", "phy1", "phy2", "phy3"))
        self.assertEqual(len(device.radios), 4)
        self.assertEqual([r.interfaces for r in device.radios], [("ap2",), ("ap0",), ("ap3",), ("ap1",)])
        self.assertEqual([r.channel for r in device.radios], [149, 36, 1, 6])
        self.assertTrue(all(not r.free for r in device.radios))

    def test_absent_or_broken_status_does_not_guess_matching_numbers(self):
        for status in ("", "__WINBOX_SNAP_WIFISTATUS__\ninvalid"):
            device = OpenWrtDeviceProbe._parse("", UCI + status + "\n__WINBOX_IWDEV__\n" + IW, "")
            self.assertTrue(all(not r.interfaces and r.channel == 0 and r.free is None for r in device.radios))

    def test_ambiguous_and_disabled_radios_are_not_mapped(self):
        mapping = radio_phy_mapping({"radio0": {"x"}, "radio1": {"x"}, "radio2": set()},
                                    {"phy0": ("x",)})
        self.assertEqual(mapping, {})
        self.assertEqual(status_radio_ifnames("__WINBOX_SNAP_WIFISTATUS__\n[]"), {})

    def test_takeover_and_inverse_mapping_work_with_four_scrambled_radios(self):
        owner = OpenWrtRadioTakeover(Mock())
        snap = UCI + "__WINBOX_SNAP_IWDEV__\n" + IW + "__WINBOX_SNAP_WIFISTATUS__\n" + json.dumps(STATUS)
        for radio, phy in enumerate((2, 0, 3, 1)):
            band = "5G" if radio < 2 else "2.4G"
            self.assertEqual(owner.resolve_radio(f"phy{phy}", snap, expected_band=band), f"radio{radio}")
            self.assertEqual(owner.resolve_phy(f"radio{radio}", snap), (f"phy{phy}", (f"ap{phy}",)))
        owner.command_runner.run.assert_not_called()

    def test_restore_only_uses_selected_radio_record(self):
        owner = OpenWrtRadioTakeover(Mock())
        owner._config_command = Mock()
        owner._wait_phy_interfaces = Mock(return_value=("ap2",))
        record = RadioTakeoverRecord("test", "radio0", "phy2", ("ap2",), "a" * 32)
        self.assertTrue(owner.restore(record))
        args = owner._config_command.call_args.args
        self.assertEqual(args[0], "takeover_restore")
        self.assertIs(args[1], record)
        owner._config_command.assert_called_once()


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.runner = Mock()
        self.runner.run.return_value = response("* 5180 MHz [36] (23 dBm)\n* 5745 MHz [149] (disabled)")

    def test_disabled_and_unsupported_channels_refused(self):
        self.assertTrue(phy_supports_channel(self.runner, "phy0", 36))
        self.assertFalse(phy_supports_channel(self.runner, "phy0", 149))
        self.assertFalse(phy_supports_channel(self.runner, "phy0", 161))

    def test_same_channel_number_in_other_band_is_not_accepted(self):
        self.runner.run.return_value = response("* 5955 MHz [1]")
        self.assertFalse(phy_supports_channel(self.runner, "phy0", 1))

    def test_unknown_timeout_cancel_and_invalid_input_stop_safely(self):
        for result in (response(""), response("", timed_out=True), response("", cancelled=True), response("", exit_code=1)):
            self.runner.run.return_value = result
            with self.assertRaises(RuntimeError):
                phy_supports_channel(self.runner, "phy0", 36)
        event = Event(); event.set()
        self.runner.reset_mock()
        with self.assertRaises(RuntimeError):
            phy_supports_channel(self.runner, "phy0", 36, event)
        self.runner.run.assert_not_called()
        with self.assertRaises(ValueError):
            phy_supports_channel(self.runner, "bad;command", 36)

    def test_explicitly_missing_monitor_mode_refused(self):
        self.runner.run.return_value = response("Supported interface modes:\n * managed\n * AP\nBand 1:\n * 5180 MHz [36]")
        self.assertFalse(phy_supports_channel(self.runner, "phy0", 36))

    def test_four_phys_choose_second_5g_for_target_channel(self):
        backend = OpenWrtCaptureBackend()
        backend.command_runner = self.runner
        backend._phy_supports_band = Mock(side_effect=lambda phy, *args: phy in {"phy0", "phy2"})
        backend._find_idle_sta_phy = Mock(return_value=None)
        def query(name, command, **kwargs):
            channel = 36 if "phy0" in command else 149
            return response(f"* {5180 if channel == 36 else 5745} MHz [{channel}]")
        self.runner.run.side_effect = query
        interfaces = {"phy0": [], "phy1": ["ap1"], "phy2": [], "phy3": ["ap3"]}
        diag = {"expected": tuple(interfaces), "excerpt": "", "note": ""}
        self.assertEqual(backend._select_scan_radio(interfaces, {"phy1": 1, "phy3": 6}, diag, "5G", None, target_channel=149), "phy2")
        interfaces["phy0"] = ["ap0"]; interfaces["phy2"] = ["ap2"]
        self.assertEqual(backend._select_scan_radio(interfaces, {"phy0": 36, "phy2": 149}, diag, "5G", None, target_channel=149), "phy2")
        self.assertEqual(self.runner.run.call_count, 4)

    def test_all_four_hardware_phys_without_interfaces_remain_eligible(self):
        backend = OpenWrtCaptureBackend()
        backend._phy_supports_band = Mock(side_effect=lambda phy, *args: phy == "phy2")
        backend._phy_supports_channel = Mock(return_value=True)
        diag = {"expected": ("phy0", "phy1", "phy2", "phy3"), "excerpt": "", "note": ""}
        self.assertEqual(backend._select_scan_radio({}, {}, diag, "5G", None, target_channel=149), "phy2")

    def test_disabled_frequency_not_considered_supported_band(self):
        backend = OpenWrtCaptureBackend(); backend.command_runner = self.runner
        self.runner.run.return_value = response("* 5180 MHz [36] (disabled)")
        self.assertFalse(backend._phy_supports_band("phy0", "5G", None))


class ParallelRadioTests(unittest.TestCase):
    def test_four_radios_assign_only_supported_band_and_channel(self):
        from modules.capture_services.parallel_handshake import RadioCapability, assign_targets
        from modules.capture_services.openwrt.models import AccessPointInfo
        radios = tuple(RadioCapability(phy, frozenset({(band, channel)})) for phy, band, channel in (
            ("phy0", "5G", 36), ("phy1", "2.4G", 1), ("phy2", "5G", 149), ("phy3", "2.4G", 6)))
        targets = tuple(AccessPointInfo(f"02:00:00:00:00:{i:02x}", channel=c, band=band)
                        for i, (band, c) in enumerate((("5G", 149), ("5G", 36), ("2.4G", 6)), 1))
        assignment, rejected = assign_targets(radios, targets)
        self.assertFalse(rejected)
        self.assertEqual(assignment["phy2"], (targets[0],))
        self.assertEqual(assignment["phy0"], (targets[1],))
        self.assertEqual(assignment["phy3"], (targets[2],))
        self.assertNotIn("phy1", assignment)


class PackageTests(unittest.TestCase):
    def test_24_10_official_634_package_can_be_checked_without_installing(self):
        ssh = NS(_client=object(), host_fingerprint="fixture")
        backend = NS(snapshot=NS(device=NS(version="24.10.6", package_architecture="aarch64_cortex-a53", package_manager="opkg")), ssh_client=ssh)
        installer = CompatibleToolInstaller(backend)
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_index", return_value={"hcxdumptool": NS(version="6.3.4-r1")}):
            result = installer.check(Event())
        self.assertEqual(result["version"], "6.3.4-r1")
        self.assertIs(installer.candidate[3], ssh._client)

    def test_634_install_preserves_old_tool_and_validates_exact_version(self):
        import hashlib
        from modules.capture_services.test_router_management import InstallationEdges, archive
        from modules.capture_services.openwrt.hcx_capabilities import read_hcx_capabilities
        fixture = InstallationEdges(); fixture.setUp()
        control = b"Package: hcxdumptool\nVersion: 6.3.4-r1\nArchitecture: test\nDepends: \n"
        blob = archive({"debian-binary": b"2.0\n", "control.tar.gz": archive({"control": control}),
                        "data.tar.gz": archive({"usr/bin/hcxdumptool": b"\x7fELFtest"})})
        candidate = list(fixture.installer.candidate)
        candidate[1] = NS(version="6.3.4-r1", url="mock", size=len(blob), sha256=hashlib.sha256(blob).hexdigest())
        fixture.installer.candidate = tuple(candidate)
        runner = Mock(); runner.run.return_value = response(HELP_634)
        capability = read_hcx_capabilities(runner)
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_bytes", return_value=blob), patch(
                "modules.capture_services.openwrt.compatible_tool.read_hcx_capabilities", return_value=capability):
            result = fixture.installer.install(Event())
        self.assertEqual(result["version"], "6.3.4")
        self.assertEqual(fixture.ssh.fs.files["/old"], b"original")
        self.assertEqual(fixture.backend.pmkid_capture.tool_selection, (fixture.ssh._client, result["path"]))

    def test_23_05_official_624_package_is_no_longer_rejected(self):
        ssh=NS(_client=object(),host_fingerprint="fixture")
        backend=NS(snapshot=NS(device=NS(version="23.05.5",package_architecture="aarch64_cortex-a53",package_manager="opkg")),ssh_client=ssh)
        installer=CompatibleToolInstaller(backend)
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_index",return_value={"hcxdumptool":NS(version="6.2.4-1")}):
            result=installer.check(Event())
        self.assertEqual(result["version"],"6.2.4-1")
        self.assertEqual(result["release"],"23.05.5")
        self.assertIn("同版本不能解决",result["note"])

    def test_624_isolated_install_validates_api_and_keeps_original(self):
        import hashlib
        from modules.capture_services.test_router_management import InstallationEdges,archive
        from modules.capture_services.test_hcx_capabilities import HELP_624
        from modules.capture_services.openwrt.hcx_capabilities import read_hcx_capabilities
        fixture=InstallationEdges();fixture.setUp()
        control=b"Package: hcxdumptool\nVersion: 6.2.4-1\nArchitecture: test\nDepends: \n"
        blob=archive({"debian-binary":b"2.0\n","control.tar.gz":archive({"control":control}),
                      "data.tar.gz":archive({"usr/bin/hcxdumptool":b"\x7fELFtest"})})
        candidate=list(fixture.installer.candidate)
        candidate[1]=NS(version="6.2.4-1",url="mock",size=len(blob),sha256=hashlib.sha256(blob).hexdigest())
        fixture.installer.candidate=tuple(candidate)
        runner=Mock();runner.run.return_value=response(HELP_624)
        capabilities=read_hcx_capabilities(runner)
        with patch("modules.capture_services.openwrt.compatible_tool.fetch_bytes",return_value=blob),patch(
                "modules.capture_services.openwrt.compatible_tool.read_hcx_capabilities",return_value=capabilities):
            result=fixture.installer.install(Event())
        self.assertEqual(result["version"],"6.2.4")
        self.assertEqual(fixture.ssh.fs.files["/old"],b"original")
        self.assertEqual(fixture.backend.pmkid_capture.tool_selection,(fixture.ssh._client,result["path"]))

    def test_634_uses_verified_modern_bpf_format(self):
        code = capture_filter(())
        self.assertEqual(filter_text(code, "6.3.4"), filter_text(code, "6.3.5"))


if __name__ == "__main__":
    unittest.main()
