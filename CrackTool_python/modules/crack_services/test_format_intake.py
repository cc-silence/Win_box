"""文件后缀与管理帧名称识别边界，只操作合成临时包。"""

import hashlib
import hmac
import struct
import tempfile
import unittest
from pathlib import Path

from modules.capture_services.openwrt import result_converter as converter
from .hash_import import is_capture_file, is_supported_file, supported_file_patterns, prepare_cap_ssids, import_handshake_files
from .target_groups import FolderIntakeJob
from .test_input_regressions import synthetic_capture, ng_block


class FormatIntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pcap, self.frames, self.ssid, _password = synthetic_capture()
        self.ap = bytes.fromhex("021122334455")
        self.sta = bytes.fromhex("0266778899aa")

    def management(self, subtype, ap=None, name=None):
        ap = ap or self.ap
        addresses = bytes([255]) * 6 + ap if subtype in (5, 8) else ap + self.sta
        header = struct.pack("<HH", subtype << 4, 0) + addresses + ap + bytes(2)
        fixed = {8: 12, 5: 12, 0: 4, 2: 10}.get(subtype, 12)
        name = self.ssid if name is None else name
        return header + bytes(fixed) + bytes((0, len(name))) + name

    def write_capture(self, name, management=(), tail=b"", ng=False):
        frames = [*management, *self.frames]
        if ng:
            blob = ng_block(0x0a0d0d0a, struct.pack("<IHHq", 0x1a2b3c4d, 1, 0, -1))
            blob += ng_block(1, struct.pack("<HHI", 105, 0, 65535))
            for frame in frames:
                blob += ng_block(6, struct.pack("<IIIII", 0, 0, 0, len(frame), len(frame)) + frame)
        else:
            blob = self.pcap[:24]
            for frame in frames:
                blob += struct.pack("<IIII", 0, 0, len(frame), len(frame)) + frame
        path = self.root / name
        path.write_bytes(blob + tail)
        return path

    def write_wkp(self, name, key_info=0x0102):
        record = bytearray(2622)
        record[:4] = b"CPWE"
        record[0x514:0x51a] = self.ap
        record[0x51a:0x520] = self.sta
        record[0x520:0x520 + len(self.ssid)] = self.ssid
        record[0x540] = len(self.ssid)
        record[0x544] = 2
        anonce, snonce = bytes(range(32)), bytes(range(32, 64))
        record[0x54c:0x56c] = anonce
        record[0x56c:0x58c] = snonce
        eapol = bytearray(99)
        eapol[0:5] = b"\x02\x03\x00\x5f\x02"
        eapol[5:7] = int(key_info).to_bytes(2, "big")
        eapol[17:49] = snonce
        mic = bytes.fromhex("11223344556677889900aabbccddeeff")
        eapol[81:97] = mic
        record[0x548:0x54c] = len(eapol).to_bytes(4, "little")
        record[0x58c:0x58c + len(eapol)] = eapol
        record[0x68c:0x69c] = mic
        path = self.root / name
        path.write_bytes(record)
        return path

    def test_all_four_management_subtypes_and_real_bssid_structure(self):
        for subtype in (8, 5, 0, 2):
            frame = self.management(subtype)
            self.assertEqual(converter._parse_beacon(frame, False), ("02:11:22:33:44:55", self.ssid.decode()))
            for offset in (16, 10 if subtype in (8, 5) else 4):
                wrong = bytearray(frame)
                wrong[offset + 5] ^= 1
                self.assertIsNone(converter._parse_beacon(wrong, False))
            for flags in (0x0100, 0x0200, 0x0400, 0x4000, 0x8000):
                wrong = struct.pack("<H", (subtype << 4) | flags) + frame[2:]
                self.assertIsNone(converter._parse_beacon(wrong, False))
        for subtype in (1, 3, 4, 9, 11, 13):
            self.assertIsNone(converter._parse_beacon(self.management(subtype), False))

    def test_truncated_tail_preserves_target_but_not_other_network_unknown(self):
        for ng in (False, True):
            path = self.write_capture("tail.pcapng-17", [self.management(5)], b"truncated", ng)
            suggestions, notes = prepare_cap_ssids((path,))
            self.assertEqual(suggestions[str(path)], self.ssid.decode(), notes)
            targets, notes = import_handshake_files((path,), self.root / f"work-{ng}", self.root)
            self.assertEqual(len(targets), 1, notes)
            other = self.management(8, ap=bytes.fromhex("021122334466"))
            path = self.write_capture("other.pcapng-18", [other], b"truncated", ng)
            suggestions, notes = prepare_cap_ssids((path,))
            self.assertEqual(suggestions[str(path)], "")
            self.assertNotIn("未找到可用 SSID", notes[str(path)])
            with self.assertRaises(ValueError):
                converter.extract_beacon_ssids(path, max_frames=1, bssid="02:11:22:33:44:55")

    def test_hidden_conflict_unsupported_and_invalid_are_distinct(self):
        path = self.write_capture("hidden.cap", [self.management(8, name=b"\0" * 8)])
        suggestions, notes = prepare_cap_ssids((path,))
        self.assertEqual(suggestions[str(path)], "")
        self.assertIn("未找到可用 SSID", notes[str(path)])
        path = self.write_capture("conflict.cap", [self.management(8), self.management(0, name=b"other")])
        self.assertIn("冲突", prepare_cap_ssids((path,))[1][str(path)])
        path.write_bytes(self.pcap[:20] + struct.pack("<I", 1) + self.pcap[24:])
        self.assertIn("不支持", prepare_cap_ssids((path,))[1][str(path)])
        path.write_bytes(b"invalid")
        self.assertNotIn("未找到可用 SSID", prepare_cap_ssids((path,))[1][str(path)])

    def test_alias_patterns_and_folder_intake_share_backend_policy(self):
        from PySide6.QtCore import QDir
        patterns = list(supported_file_patterns())
        for name in ("a.hc22000", "a.HC22000", "a.wkp", "a.WKP", "a.pcapng-0", "a.PCAPNG-123456"):
            self.assertTrue(is_supported_file(name))
            self.assertTrue(QDir.match(patterns, name))
        for name in ("a.pcapng-", "a.pcapng-1x", "a.pcapng-12.bak", "a.pcapng-\u0661"):
            self.assertFalse(is_supported_file(name))
        self.assertFalse(is_capture_file("a.hc22000"))
        path = self.write_capture("session.PCAPNG-12", [self.management(2)], ng=True)
        hashes = converter.write_22000(path, self.ssid.decode(), "", self.root / "session.HC22000")
        (self.root / "bad.pcapng-x").write_bytes(b"invalid")
        job = FolderIntakeJob("intake", ((str(self.root),), ""))
        job._run()
        self.assertFalse(job.error)
        entries, groups, suggestions, notes, diagnostics = job.result
        self.assertEqual({p for p, _g in entries}, {str(path), str(hashes)})
        self.assertEqual(len(groups), 1)
        self.assertEqual({g for _p, g in entries}, {groups[0].group_id})
        self.assertEqual(suggestions[str(path)], self.ssid.decode(), notes)
        self.assertIn(str(path), diagnostics)

    def test_wkp_import_uses_shared_22000_validation(self):
        path = self.write_wkp("ewsa.WKP")
        targets, notes = import_handshake_files((path,), self.root / "wkp-work", self.root)
        self.assertEqual(len(targets), 1, notes)
        self.assertEqual(targets[0].source, str(path))
        self.assertEqual(targets[0].ssid, self.ssid.decode())
        self.assertEqual(targets[0].bssid, "02:11:22:33:44:55")
        fields = Path(targets[0].hash_file).read_text(encoding="ascii").strip().split("*")
        self.assertEqual(fields[2], "11223344556677889900aabbccddeeff")
        self.assertEqual(fields[3], self.ap.hex())
        self.assertEqual(fields[4], self.sta.hex())
        self.assertEqual(fields[5], self.ssid.hex())
        self.assertEqual(fields[8], "80")
        self.assertEqual(bytes.fromhex(fields[7])[81:97], bytes(16))

    def test_wkp_bad_records_are_reported_without_discarding_good_records(self):
        good = self.write_wkp("good.wkp").read_bytes()
        bad = bytearray(good)
        bad[:4] = b"FAIL"
        mixed = self.root / "mixed.wkp"
        mixed.write_bytes(bytes(bad) + good)
        targets, notes = import_handshake_files((mixed,), self.root / "mixed-work", self.root)
        self.assertEqual(len(targets), 1, notes)
        self.assertTrue(any("1 条记录无效已跳过" in note for note in notes), notes)
        truncated = self.root / "truncated.wkp"
        truncated.write_bytes(good[:-1])
        rejected, rejected_notes = import_handshake_files(
            (truncated,), self.root / "truncated-work", self.root)
        self.assertFalse(rejected)
        self.assertTrue(any("整数倍" in note for note in rejected_notes), rejected_notes)

    def test_qos_m2m3_with_keydata_and_independent_mic_validation(self):
        # 使用与实际包相同的消息位、QoS 和长度，地址、nonce、名称及密码均为合成值。
        _, frames, ssid, password = synthetic_capture()
        anonce, snonce = bytes(range(32)), bytes(range(32, 64))
        context = min(self.ap, self.sta) + max(self.ap, self.sta) + anonce + snonce
        pmk = hashlib.pbkdf2_hmac("sha1", password, ssid, 4096, 32)
        kck = hmac.new(pmk, b"Pairwise key expansion\0" + context + b"\0", hashlib.sha1).digest()[:16]
        self.frames = []
        for frame, info, size in ((frames[1], 0x010a, 22), (frames[2], 0x13ca, 56)):
            eapol = bytearray(frame[32:] + bytes(size))
            eapol[2:4] = (len(eapol) - 4).to_bytes(2, "big")
            eapol[5:7] = info.to_bytes(2, "big")
            eapol[97:99] = size.to_bytes(2, "big")
            eapol[81:97] = bytes(16)
            eapol[81:97] = hmac.new(kck, eapol, hashlib.sha1).digest()[:16]
            self.frames.append(bytes([frame[0] | 0x80]) + frame[1:24] + bytes(2) + frame[24:32] + eapol)
        for ng in (False, True):
            path = self.write_capture("untrusted-name.pcapng-12" if ng else "untrusted-name.cap",
                                      [self.management(8)], ng=ng)
            self.assertEqual(converter.analyze_handshake_cap(path)[0].status, "m2m3")
            suggestions, _ = prepare_cap_ssids([path])
            self.assertEqual(suggestions[str(path)], ssid.decode())
            targets, notes = import_handshake_files([path], self.root / f"pair-{ng}", self.root)
            self.assertEqual(len(targets), 1, notes)
            fields = Path(targets[0].hash_file).read_text().strip().split("*")
            self.assertEqual(fields[-1], "02")
            self.assertEqual(bytes.fromhex(fields[6]), anonce)
            eapol = bytes.fromhex(fields[7])
            self.assertEqual(eapol[17:49], snonce)
            self.assertEqual(eapol[81:97], bytes(16))
            self.assertEqual(bytes.fromhex(fields[2]), hmac.new(kck, eapol, hashlib.sha1).digest()[:16])
        for delta in (0, 2):
            wrong = bytearray(self.frames[1])
            wrong[34 + 9:34 + 17] = (7 + delta).to_bytes(8, "big")
            original = self.frames[1]
            self.frames[1] = bytes(wrong)
            path = self.write_capture("mismatch.cap")
            self.assertEqual(converter.analyze_handshake_cap(path)[0].status, "partial")
            self.frames[1] = original
        wrong = bytearray(self.frames[1])
        wrong[34 + 6] = (wrong[34 + 6] & 0xf8) | 1
        self.frames[1] = bytes(wrong)
        self.assertEqual(converter.analyze_handshake_cap(self.write_capture("version.cap"))[0].status, "partial")

    def test_unusable_pairs_block_names_and_manual_name_recovers_name_only_failure(self):
        original = self.frames
        for frames, status in (([], "none"), ([original[0], original[0]], "partial"),
                               ([original[1], original[3]], "partial")):
            self.frames = frames
            path = self.write_capture("no-pair.cap")
            self.assertEqual(converter.analyze_handshake_cap(path)[0].status, status)
            suggestions, notes = prepare_cap_ssids([path])
            self.assertIsNone(suggestions[str(path)])
            self.assertIn("完整原始包", notes[str(path)])
            targets, _ = import_handshake_files([path], self.root / "blocked", self.root,
                                               {str(path): self.ssid.decode()})
            self.assertFalse(targets)
        self.frames = original
        wrong = bytearray(original[0])
        wrong[32 + 6] = (wrong[32 + 6] & 0xf8) | 1
        self.frames = [bytes(wrong), original[1]]
        self.assertEqual(converter.analyze_handshake_cap(self.write_capture("version-m1.cap"))[0].status, "partial")
        self.frames = original
        path = self.write_capture("conflict.cap", [self.management(8), self.management(0, name=b"other")])
        self.assertEqual(prepare_cap_ssids([path])[0][str(path)], "")
        targets, notes = import_handshake_files([path], self.root / "manual", self.root,
                                               {str(path): self.ssid.decode()})
        self.assertEqual(len(targets), 1, notes)
        self.assertEqual(targets[0].ssid, self.ssid.decode())


if __name__ == "__main__":
    unittest.main()
