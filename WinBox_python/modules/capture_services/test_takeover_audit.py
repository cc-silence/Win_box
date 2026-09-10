"""接管恢复后只读自检回归：仅离线解析快照文本，不执行任何远端命令。"""

import unittest
from types import SimpleNamespace

from modules.capture_services.openwrt.radio_takeover import (
    OpenWrtRadioTakeover,
    _parse_iwdev_interfaces,
    _parse_status_ifnames,
    _parse_uci_wireless_sections,
)


def make_snapshot(sections, running, status_entries):
    """拼一段无线快照文本，供只读自检解析。

    sections: [(name, device, mode, mac, disabled)]，写进 uci show wireless 段。
    running: {phy: [(ifname, mac)]}，写进 iw dev 段。
    status_entries: [(section, ifname)]，写进 wifi status JSON 段。
    """

    lines = ["wireless.radio0=wifi-device", "wireless.globals=1"]
    for name, device, mode, mac, disabled in sections:
        lines.append(f"wireless.{name}=wifi-iface")
        lines.append(f"wireless.{name}.device='{device}'")
        lines.append(f"wireless.{name}.mode='{mode}'")
        lines.append(f"wireless.{name}.macaddr='{mac}'")
        if disabled is not None:
            lines.append(f"wireless.{name}.disabled='{1 if disabled else 0}'")
    lines.append("__WINBOX_SNAP_IWDEV__")
    for phy, ifaces in running.items():
        lines.append(f"phy#{phy[3:]}")
        for ifname, mac in ifaces:
            if mac:
                lines.append(f"\tInterface {ifname}")
                lines.append(f"\t\ttype managed")
                lines.append(f"\t\taddr {mac}")
            else:
                lines.append(f"\tInterface {ifname}")
                lines.append(f"\t\ttype AP")
    lines.append("__WINBOX_SNAP_WIFISTATUS__")
    radios = {"radio0": {"up": True, "interfaces": []}}
    for section, ifname in status_entries:
        radios["radio0"]["interfaces"].append(
            {"section": section, "ifname": ifname, "config": {}}
        )
    import json

    lines.append(json.dumps(radios))
    return "\n".join(lines) + "\n"


class FakeRunner:
    def __init__(self, snapshot_text):
        self._text = snapshot_text

    def run(self, _name, _command, timeout=20, cancel_event=None):
        return SimpleNamespace(
            stdout=self._text,
            stderr="",
            exit_code=0,
            cancelled=False,
            timed_out=False,
        )


class TakeoverAuditTests(unittest.TestCase):
    """验证恢复后只读自检只识别真实差异，纯净状态零噪音。"""

    def setUp(self):
        self.takeover = OpenWrtRadioTakeover(None)

    def audit(self, snapshot_text, radio="radio0", phy="phy0", interfaces=()):
        takeover = OpenWrtRadioTakeover(FakeRunner(snapshot_text))
        return takeover.audit_restore(
            type("R", (), {"radio": radio, "phy": phy, "interfaces": tuple(interfaces)})()
        )

    def test_clean_state_returns_empty(self):
        text = make_snapshot(
            [
                ("wifinet0", "radio0", "ap", "54:75:95:A1:19:B3", False),
                ("wifinet2", "radio0", "sta", "A2:06:EC:40:78:68", True),
                ("wifinet3", "radio0", "sta", "72:A5:7C:01:43:5F", False),
            ],
            {
                "phy0": [
                    ("phy0-ap0", "54:75:95:a1:19:b3"),
                    ("phy0-sta0", "72:a5:7c:01:43:5f"),
                ]
            },
            [("wifinet0", "phy0-ap0"), ("wifinet3", "phy0-sta0")],
        )
        result = self.audit(text, interfaces=("phy0-sta0", "phy0-ap0"))
        self.assertEqual(result, "")

    def test_disabled_section_still_running_detected(self):
        text = make_snapshot(
            [
                ("wifinet0", "radio0", "ap", "54:75:95:A1:19:B3", False),
                ("wifinet2", "radio0", "sta", "A2:06:EC:40:78:68", True),
            ],
            {
                "phy0": [
                    ("phy0-ap0", "54:75:95:a1:19:b3"),
                    ("phy0-sta1", "a2:06:ec:40:78:68"),
                ]
            },
            [("wifinet0", "phy0-ap0"), ("wifinet2", "phy0-sta1")],
        )
        result = self.audit(text, interfaces=("phy0-ap0",))
        self.assertIn("禁用", result)
        self.assertIn("wifinet2", result)

    def test_disabled_detected_by_mac_even_without_status_entry(self):
        text = make_snapshot(
            [
                ("wifinet2", "radio0", "sta", "A2:06:EC:40:78:68", True),
            ],
            {"phy0": [("phy0-sta1", "A2:06:EC:40:78:68")]},
            [("wifinet2", "phy0-sta1")],
        )
        result = self.audit(text, interfaces=())
        self.assertIn("wifinet2", result)

    def test_enabled_but_not_before_section_detected(self):
        text = make_snapshot(
            [
                ("wifinet0", "radio0", "ap", "54:75:95:A1:19:B3", False),
                ("wifinet3", "radio0", "sta", "72:A5:7C:01:43:5F", False),
            ],
            {
                "phy0": [
                    ("phy0-ap0", "54:75:95:a1:19:b3"),
                    ("phy0-sta0", "72:a5:7c:01:43:5f"),
                ]
            },
            [("wifinet0", "phy0-ap0"), ("wifinet3", "phy0-sta0")],
        )
        result = self.audit(text, interfaces=("phy0-ap0",))
        self.assertIn("被拉起", result)
        self.assertIn("wifinet3", result)

    def test_garbage_snapshot_returns_empty(self):
        self.assertEqual(self.audit("not a snapshot\nno wireless here"), "")

    def test_phy_fallback_from_radio_index(self):
        text = make_snapshot(
            [
                ("wifinet2", "radio0", "sta", "A2:06:EC:40:78:68", True),
            ],
            {"phy0": [("phy0-sta1", "A2:06:EC:40:78:68")]},
            [("wifinet2", "phy0-sta1")],
        )
        result = self.audit(text, phy="", interfaces=())
        self.assertIn("wifinet2", result)

    def test_parsers_on_shaped_snapshot(self):
        text = make_snapshot(
            [
                ("wifinet0", "radio0", "ap", "54:75:95:A1:19:B3", False),
                ("wifinet2", "radio0", "sta", "A2:06:EC:40:78:68", True),
            ],
            {"phy0": [("phy0-ap0", "54:75:95:a1:19:b3")]},
            [("wifinet0", "phy0-ap0")],
        )
        sections = _parse_uci_wireless_sections(text)
        self.assertTrue(sections["wifinet2"]["disabled"])
        self.assertFalse(sections["wifinet0"]["disabled"])
        self.assertEqual(
            sections["wifinet2"]["macaddr"], "a2:06:ec:40:78:68"
        )
        self.assertEqual(_parse_status_ifnames(text), {"wifinet0": "phy0-ap0"})
        self.assertEqual(
            _parse_iwdev_interfaces(text)["phy0"], [("phy0-ap0", "54:75:95:a1:19:b3")]
        )


if __name__ == "__main__":
    unittest.main()