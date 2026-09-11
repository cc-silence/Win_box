"""合成帧解释执行实际 BPF 指令；不使用无线设备或远端工具。"""

import struct
import unittest

from modules.capture_services.openwrt.hcx_filter import (
    LEGACY_CLIENT_OUIS, MAX_TARGETS, capture_filter, filter_text, normalize_targets,
)


AP = "02:10:20:30:40:50"
OTHER = "02:10:20:30:40:51"
STA = "02:aa:bb:cc:dd:ee"


def evaluate(code, packet):
    """最小经典 BPF 测试解释器，按内核的大端载入/越界拒绝/跳转规则执行。"""

    a, x, pc = 0, 0, 0
    memory = [0] * 16
    for _ in range(len(code)):
        op, yes, no, k = code[pc]
        pc += 1
        if op in (0x30, 0x50, 0x40, 0x48):
            offset = k + (x if op != 0x30 else 0)
            size = {0x30: 1, 0x50: 1, 0x40: 4, 0x48: 2}[op]
            if offset + size > len(packet):
                return 0
            a = int.from_bytes(packet[offset:offset + size], "big")
        elif op == 0x00:
            a = k
        elif op == 0x02:
            memory[k] = a
        elif op == 0x61:
            x = memory[k]
        elif op == 0x07:
            x = a
        elif op == 0x87:
            a = x
        elif op == 0x64:
            a = (a << k) & 0xffffffff
        elif op == 0x74:
            a >>= k
        elif op == 0x54:
            a &= k
        elif op == 0x4c:
            a |= x
        elif op == 0x04:
            a = (a + k) & 0xffffffff
        elif op == 0x0c:
            a = (a + x) & 0xffffffff
        elif op in (0x15, 0x35, 0x25):
            condition = {0x15: a == k, 0x35: a >= k, 0x25: a > k}[op]
            pc += yes if condition else no
        elif op == 0x05:
            pc += k
        elif op == 0x06:
            return k
        else:
            raise AssertionError(f"unsupported opcode {op:x}")
    raise AssertionError("BPF did not return")


def frame(fc=0x08, flags=2, ap=AP, radiotap=8, keyinfo=0x008a, rc=1, eap_type=3):
    """构造普通基础设施双向/QoS 数据和管理帧，地址均为合成测试值。"""

    mac = lambda value: bytes.fromhex(value.replace(":", ""))
    if flags & 3 == 1:
        addresses = mac(ap) + mac(STA) + mac(OTHER)
    elif flags & 3 == 2:
        addresses = mac(STA) + mac(ap) + mac(OTHER)
    else:
        addresses = mac(STA) + mac(OTHER) + mac(ap)
    header = bytes((fc, flags, 0, 0)) + addresses + b"\x00\x00"
    if fc in (0x08, 0x88):
        key = b"\x02" + struct.pack(">HHQ", keyinfo, 16, rc) + bytes(82)
        body = (b"\x00\x00" if fc == 0x88 else b"") + bytes.fromhex("aaaa03000000888e")
        body += bytes((2, eap_type)) + struct.pack(">H", len(key)) + key
    else:
        body = bytes(12) + b"\x00\x04test"
    return b"\x00\x00" + struct.pack("<H", radiotap) + bytes(radiotap - 4) + header + body


class FilterBytecodeTests(unittest.TestCase):
    def test_full_mac_and_ds_direction_not_any_address(self):
        code = capture_filter((AP,))
        for fc in (0x08, 0x88):
            for ds in (0, 1, 2):
                self.assertTrue(evaluate(code, frame(fc, ds)))
                wrong = bytearray(frame(fc, ds, ap=OTHER))
                offset = {0: 4, 1: 10, 2: 16}[ds]
                wrong[8 + offset:8 + offset + 6] = bytes.fromhex(AP.replace(":", ""))
                self.assertFalse(evaluate(code, wrong))

    def test_beacon_and_probe_response_scope(self):
        code = capture_filter((AP,))
        for fc in (0x80, 0x50):
            self.assertTrue(evaluate(code, frame(fc, 0)))
            self.assertFalse(evaluate(code, frame(fc, 0, ap=OTHER)))

    def test_variable_radiotap_little_endian_and_qos(self):
        for size in (8, 18, 64, 256, 513):
            for fc in (0x08, 0x88, 0x80):
                self.assertTrue(evaluate(capture_filter((AP,)), frame(fc, 0, radiotap=size)))

    def test_each_byte_truncation_of_key_frame_is_rejected(self):
        for fc in (0x08, 0x88):
            packet = frame(fc)
            for length in range(len(packet)):
                self.assertFalse(evaluate(capture_filter((AP,)), packet[:length]), (fc, length))

    def test_authentication_association_control_null_and_action_are_rejected(self):
        code = capture_filter()
        for fc in (0xb0, 0x00, 0x10, 0x20, 0x30, 0x40, 0xd0, 0xd4, 0x48, 0xc8):
            self.assertFalse(evaluate(code, frame(fc, 0)), hex(fc))

    def test_non_key_eapol_and_wrong_llc_are_rejected(self):
        code = capture_filter()
        for kind in (0, 1, 2, 4, 5, 255):
            self.assertFalse(evaluate(code, frame(eap_type=kind)))
        packet = bytearray(frame())
        packet[8 + 24 + 6] = 0x08
        self.assertFalse(evaluate(code, packet))

    def test_wds_protected_order_fragments_and_amsdu_are_rejected(self):
        code = capture_filter()
        for flags in (3, 0x42, 0x82, 6):
            self.assertFalse(evaluate(code, frame(flags=flags)))
        for offset, value in ((8 + 22, 1), (8 + 24, 0x80)):
            packet = bytearray(frame(0x88))
            packet[offset] = value
            self.assertFalse(evaluate(code, packet))

    def test_bad_radiotap_version_and_length_are_rejected(self):
        for offset, value in ((0, 1), (2, 0), (3, 255)):
            packet = bytearray(frame())
            packet[offset] = value
            self.assertFalse(evaluate(capture_filter(), packet))

    def test_all_four_key_messages_and_pmkid_data_are_retained(self):
        for keyinfo in (0x008a, 0x010a, 0x13ca, 0x030a):
            self.assertTrue(evaluate(capture_filter((AP,)), frame(keyinfo=keyinfo)))

    def test_legacy_m1_random_client_ouis_block_ack_but_not_other_messages(self):
        code = capture_filter((AP,), legacy_624=True)
        for oui in LEGACY_CLIENT_OUIS:
            for fc in (0x08, 0x88):
                packet = bytearray(frame(fc, keyinfo=0x008a))
                packet[12:15] = oui.to_bytes(3, "big")
                self.assertFalse(evaluate(code, packet))
                # Skip LLC (8), EAPOL header (4), descriptor (1), and high byte (1).
                packet[8 + (26 if fc == 0x88 else 24) + 14] = 0x0a
                self.assertTrue(evaluate(code, packet))
        self.assertTrue(evaluate(code, frame()))

    def test_legacy_m3_replay_range_and_boundaries(self):
        code = capture_filter(legacy_624=True)
        for rc in (0xefff, 0xf000, 0xfffe, 0xffff, 0x10000, 0x10000f000):
            for fc in (0x08, 0x88):
                self.assertEqual(bool(evaluate(code, frame(fc, keyinfo=0x13ca, rc=rc))),
                                 not 0xf000 <= rc <= 0xfffe)
            self.assertTrue(evaluate(code, frame(keyinfo=0x010a, rc=rc)))

    def test_probe_requests_only_for_legacy_global_beacon(self):
        self.assertTrue(evaluate(capture_filter(legacy_624=True, collect_requests=True), frame(0x40, 0)))
        for options in ({"collect_requests": True}, {"targets": (AP,), "legacy_624": True, "collect_requests": True}):
            with self.assertRaises(ValueError):
                capture_filter(**options)

    def test_target_limits_normalization_and_last_target(self):
        targets = tuple(f"02:00:00:00:00:{index:02x}" for index in range(MAX_TARGETS))
        self.assertEqual(normalize_targets((AP.lower(), AP)), (AP,))
        code = capture_filter(targets, legacy_624=True)
        self.assertLess(len(code), 4096)
        for ap in targets:
            self.assertTrue(evaluate(code, frame(ap=ap)))
        with self.assertRaises(ValueError):
            normalize_targets(targets + (AP,))
        for targets in (("ff:ff:ff:ff:ff:ff",), ("00:00:00:00:00:00",), ("03:00:00:00:00:01",), AP):
            with self.assertRaises(ValueError):
                normalize_targets(targets)

    def test_serialization_matches_both_upstream_readers(self):
        code = capture_filter((AP,))
        old = filter_text(code, "6.2.4").splitlines()
        new = filter_text(code, "6.3.5").splitlines()
        self.assertEqual(int(old[0]), len(code))
        self.assertEqual(old[1:], new)
        self.assertEqual(tuple(tuple(map(int, row.split())) for row in new), code)
        for index, (op, yes, no, k) in enumerate(code):
            if op in (0x15, 0x25, 0x35):
                self.assertTrue(0 <= yes <= 255 and 0 <= no <= 255)
                self.assertLess(index + 1 + max(yes, no), len(code))
            elif op == 0x05:
                self.assertTrue(0 <= k < len(code) - index - 1)


if __name__ == "__main__":
    unittest.main()
