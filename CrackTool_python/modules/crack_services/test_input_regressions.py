"""设备样本及合成数据的离线回归，不运行真实破解或无线操作。"""

import hashlib
import hmac
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from modules.capture_services.openwrt import result_converter as converter
from .device_probe import _parse_devices, probe_hashcat
from .hash_import import import_handshake_files


NVIDIA_INFO = """Successfully initialized NVIDIA main driver CUDA runtime library.
Failed to initialize NVIDIA RTC library.
CUDA Toolkit not installed.
Falling back to OpenCL runtime.
OpenCL Info:
OpenCL Platform ID #1
  Vendor.........: NVIDIA Corporation
  Name...........: NVIDIA CUDA
  Version........: OpenCL 3.0 CUDA 13.1.117
  Backend Device ID #01
    Type...........: GPU
    Name...........: NVIDIA GeForce RTX 5060 Ti
    Driver.Version.: 591.74
    PCI.Addr.BDF...: 01:00.0
"""


def synthetic_capture():
    """用固定已知密码构造 WPA2 四帧，MIC 独立按 PTK 派生计算。"""
    ap, sta = bytes.fromhex("021122334455"), bytes.fromhex("0266778899aa")
    anonce, snonce = bytes(range(32)), bytes(range(32, 64))
    ssid, password = b" synthetic ssid ", b"test-password"
    pmk = hashlib.pbkdf2_hmac("sha1", password, ssid, 4096, 32)
    context = min(ap, sta) + max(ap, sta) + min(anonce, snonce) + max(anonce, snonce)
    kck = hmac.new(pmk, b"Pairwise key expansion\0" + context + b"\0", hashlib.sha1).digest()[:16]
    packets = []
    for info, nonce, replay, from_ap in ((0x008a, anonce, 7, True), (0x010a, snonce, 7, False),
                                        (0x03ca, anonce, 8, True), (0x030a, bytes(32), 8, False)):
        eapol = bytearray(b"\x02\x03\x00\x5f" + bytes(95))
        eapol[4] = 2
        eapol[5:7] = info.to_bytes(2, "big")
        eapol[9:17] = replay.to_bytes(8, "big")
        eapol[17:49] = nonce
        if info & 0x100:
            eapol[81:97] = hmac.new(kck, eapol, hashlib.sha1).digest()[:16]
        header = struct.pack("<HH", 0x0208 if from_ap else 0x0108, 0)
        header += (sta + ap if from_ap else ap + sta) + ap + bytes(2)
        packets.append(header + b"\xaa\xaa\x03\0\0\0\x88\x8e" + eapol)
    pcap = struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 105)
    for frame in packets:
        pcap += struct.pack("<IIII", 0, 0, len(frame), len(frame)) + frame
    return pcap, packets, ssid, password


def ng_block(kind, body, endian="<"):
    """按规范对齐块体并写前后长度。"""
    body += bytes(-len(body) % 4)
    length = len(body) + 12
    return struct.pack(endian + "II", kind, length) + body + struct.pack(endian + "I", length)


class InputRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pcap, self.frames, self.ssid, self.password = synthetic_capture()
        self.source = self.root / "wrong-filename.cap"
        self.source.write_bytes(self.pcap)

    def test_user_nvidia_sample_and_explicit_cpu_type(self):
        devices = _parse_devices(NVIDIA_INFO)
        self.assertEqual([(d.device_id, d.kind, d.backend, d.name) for d in devices],
                         [("1", "gpu", "OpenCL", "NVIDIA GeForce RTX 5060 Ti")])
        extra = "\nOpenCL Platform ID #2\nBackend Device ID #02\nType...........: CPU\nName...........: Intel Core\n"
        self.assertEqual(_parse_devices(NVIDIA_INFO + extra)[1].kind, "cpu")
        cuda = "CUDA Info:\nBackend Device ID #01 (Alias: #02)\nName...........: NVIDIA Test\n"
        self.assertEqual(_parse_devices(cuda)[0].kind, "gpu")
        with patch("modules.crack_services.device_probe._run_capture", side_effect=[(0, "v7.1.2"), (0, NVIDIA_INFO)]):
            version, devices, warnings = probe_hashcat(self.source)
        self.assertEqual(version, "7.1.2")
        self.assertEqual(len(devices), 1)
        self.assertIn(NVIDIA_INFO.strip(), warnings[-1])

    def verify_hash(self, line):
        """从输出字段重新派生 KCK，证明转换结果对已知密码仍可校验。"""
        fields = line.split("*")
        mic, ap, sta, ssid, anonce, eapol = [bytes.fromhex(value) for value in fields[2:8]]
        self.assertEqual(ssid, self.ssid)
        self.assertEqual(eapol[81:97], bytes(16))
        snonce = eapol[17:49]
        context = min(ap, sta) + max(ap, sta) + min(anonce, snonce) + max(anonce, snonce)
        for password, expected in ((self.password, True), (b"wrong-password", False)):
            pmk = hashlib.pbkdf2_hmac("sha1", password, ssid, 4096, 32)
            kck = hmac.new(pmk, b"Pairwise key expansion\0" + context + b"\0", hashlib.sha1).digest()[:16]
            self.assertEqual(hmac.compare_digest(mic, hmac.new(kck, eapol, hashlib.sha1).digest()[:16]), expected)

    def test_complete_and_22000_known_password(self):
        analysis, _ = converter.analyze_handshake_cap(self.source)
        self.assertEqual(analysis.status, "complete")
        output = converter.write_22000(self.source, self.ssid.decode(), analysis.ap, self.root / "out.22000")
        lines = output.read_text().splitlines()
        self.assertEqual([line.split("*")[-1] for line in lines], ["00", "02"])
        for line in lines:
            self.verify_hash(line)

    def test_pcapng_interfaces_endianness_and_packet_blocks(self):
        for endian in ("<", ">"):
            for kind in (6, 2, 3):
                with self.subTest(endian=endian, kind=kind):
                    blob = ng_block(0x0a0d0d0a, struct.pack(endian + "IHHq", 0x1a2b3c4d, 1, 0, -1), endian)
                    blob += ng_block(1, struct.pack(endian + "HHI", 127, 0, 65535), endian)
                    for frame in self.frames:
                        data = b"\0\0\x08\0\0\0\0\0" + frame
                        if kind == 6:
                            prefix = struct.pack(endian + "IIIII", 0, 0, 0, len(data), len(data))
                        elif kind == 2:
                            prefix = struct.pack(endian + "HHIIII", 0, 0, 0, 0, len(data), len(data))
                        else:
                            prefix = struct.pack(endian + "I", len(data))
                        blob += ng_block(kind, prefix + data, endian)
                    path = self.root / "fixture.pcapng"
                    path.write_bytes(blob)
                    self.assertEqual(converter.analyze_handshake_cap(path)[0].status, "complete")
                    out = converter.write_22000(path, self.ssid.decode(), "", self.root / "ng.22000")
                    self.verify_hash(out.read_text().splitlines()[0])

    def test_hccapx_official_layout_and_openwrt_entry(self):
        from modules.capture_services.backends.openwrt_backend import _convert_handshake_products
        target = SimpleNamespace(ssid=self.ssid.decode(), bssid="02:11:22:33:44:55")
        hc, note, hcx, hcx_note = _convert_handshake_products(self.source, target, self.root, "fixture", "complete", {"generate_22000": True})
        self.assertEqual((note, hcx_note), ("", ""))
        self.verify_hash(Path(hc).read_text().splitlines()[0])
        raw = Path(hcx).read_bytes()
        self.assertEqual(len(raw), 393)
        self.assertEqual(raw[:4], b"HCPX")
        self.assertEqual(raw[65:97], bytes(range(32)))
        self.assertEqual(raw[97:103], bytes.fromhex("0266778899aa"))
        self.assertEqual(raw[137 + 81:137 + 97], bytes(16))
        targets, notes = import_handshake_files([hcx], self.root / "hcx-import", self.root)
        self.assertEqual(len(targets), 1, notes)
        self.assertEqual(targets[0].mode, "22000")
        self.verify_hash(Path(targets[0].hash_file).read_text().strip())

    def test_legacy_winbox_hccapx_import_export_roundtrip(self):
        """复现旧写入布局，验证修复后地址、nonce 和已知密码校验不丢失。"""
        from .export_package import export_targets

        m1, m2 = self.frames[0][32:], self.frames[1][32:]
        legacy = struct.pack("<4sIBB32sB16s6s6s32s32sH256s", b"HCCAPX", 4, 0,
                             len(self.ssid), self.ssid, 2, m2[81:97],
                             bytes.fromhex("021122334455"), bytes.fromhex("0266778899aa"),
                             m1[17:49], m2[17:49], len(m2), m2)
        self.assertEqual(legacy[:8], b"HCCA\x04\x00\x00\x00")
        source = self.root / "legacy.hccapx"
        source.write_bytes(legacy + legacy)
        targets, notes = import_handshake_files([source], self.root / "legacy-work", self.root)
        self.assertEqual(len(targets), 1, notes)
        self.assertIn("2 条旧 WinBox", notes[0])
        for line in Path(targets[0].hash_file).read_text().splitlines():
            self.verify_hash(line)
        exported, notes = export_targets(targets, "hccapx", self.root / "export")
        self.assertEqual(len(exported), 1, notes)
        raw = Path(exported[0]).read_bytes()
        self.assertEqual(len(raw), 786)
        for offset in (0, 393):
            self.assertEqual(raw[offset:offset + 8], b"HCPX\x04\x00\x00\x00")
            self.assertEqual(raw[offset + 65:offset + 97], m1[17:49])
            self.assertEqual(raw[offset + 97:offset + 103], bytes.fromhex("0266778899aa"))
        restored, notes = import_handshake_files(exported, self.root / "roundtrip", self.root)
        self.assertEqual(len(restored), 1, notes)
        self.assertEqual(Path(restored[0].hash_file).read_bytes(), Path(targets[0].hash_file).read_bytes())
        copied, notes = export_targets(restored, "hccapx", self.root / "standard-copy")
        self.assertEqual(len(copied), 1, notes)
        self.assertEqual(Path(copied[0]).read_bytes(), raw)
        self.assertEqual(source.read_bytes(), legacy + legacy)
        for damaged in (legacy[:103] + bytes(32) + legacy[135:], legacy[:-1]):
            source.write_bytes(damaged)
            rejected, notes = import_handshake_files([source], self.root / "reject", self.root)
            self.assertFalse(rejected, notes)
            with self.assertRaises(ValueError):
                converter.normalize_hccapx_record(damaged)
            exported, notes = export_targets(targets, "hccapx", self.root / "independent-export")
            self.assertEqual(len(exported), 1, notes)
            self.assertEqual(Path(exported[0]).read_bytes(), raw)
            self.assertEqual(source.read_bytes(), damaged)

    def _synthetic_hccapx_record(self, **overrides):
        ssid = b"test-net"
        snonce = bytes(range(32, 64))
        eapol = bytearray(b"\x02\x03\x00\x5f" + bytes(95))
        eapol[17:49] = snonce
        record = dict(signature=b"HCPX", version=4, pair=0, length=len(ssid), ssid=ssid,
                      keyver=2, mic=bytes(16), ap=bytes.fromhex("021122334455"),
                      anonce=bytes(range(32)), sta=bytes.fromhex("0266778899aa"),
                      snonce=snonce, size=99, eapol=bytes(eapol))
        record.update(overrides)
        return struct.pack("<4sIBB32sB16s6s32s6s32sH256s",
                           record["signature"], record["version"], record["pair"],
                           record["length"], record["ssid"].ljust(32, b"\x00"),
                           record["keyver"], record["mic"], record["ap"],
                           record["anonce"], record["sta"], record["snonce"],
                           record["size"], record["eapol"].ljust(256, b"\x00"))

    def test_hccapx_partial_import_and_specific_reasons(self):
        good = self._synthetic_hccapx_record()
        bad = bytearray(self._synthetic_hccapx_record())
        bad[0:4] = b"XXXX"
        path = self.root / "mixed.hccapx"
        path.write_bytes(good + bytes(bad))
        targets, notes = import_handshake_files([str(path)], self.root / "work5", self.root)
        self.assertEqual(len(targets), 1, notes)
        self.assertIn("1 条记录无效已跳过", notes[0])
        self.assertIn("签名", notes[0])
        self.assertEqual(targets[0].ssid, "test-net")
        for kwargs, keyword in (({"version": 5}, "版本"), ({"pair": 3}, "M3+M4"),
                                ({"keyver": 0}, "密钥版本"), ({"snonce": bytes(32)}, "nonce")):
            bad_path = self.root / "bad.hccapx"
            bad_path.write_bytes(self._synthetic_hccapx_record(**kwargs))
            rejected, reject_notes = import_handshake_files(
                [str(bad_path)], self.root / "work6", self.root)
            self.assertFalse(rejected)
            self.assertIn(keyword, reject_notes[0])
        tiny = self.root / "tiny.hccapx"
        tiny.write_bytes(b"\x00" * 100)
        rejected, reject_notes = import_handshake_files([str(tiny)], self.root / "work7", self.root)
        self.assertFalse(rejected)
        self.assertIn("没有完整记录", reject_notes[0])

    def test_truncated_eapol_and_wrong_direction_are_rejected(self):
        frame = bytearray(self.frames[1])
        frame[34:36] = b"\0\x01"
        self.assertEqual(converter._parse_eapol_key_frame(frame, False)["kind"], "other")
        frame = bytearray(self.frames[1])
        frame[:2] = b"\x08\x02"
        self.assertEqual(converter._parse_eapol_key_frame(frame, False)["kind"], "other")

    def test_import_requires_explicit_ssid_and_preserves_spaces(self):
        targets, notes = import_handshake_files([self.source], self.root / "work", self.root)
        self.assertFalse(targets)
        self.assertTrue(self.source.exists())
        targets, notes = import_handshake_files([self.source], self.root / "work", self.root,
                                               {str(self.source): self.ssid.decode()})
        self.assertEqual(len(targets), 1, notes)
        self.verify_hash(Path(targets[0].hash_file).read_text().splitlines()[0])

    def test_beacon_ssid_auto_resolve(self):
        from modules.crack_services.hash_import import suggest_cap_ssids
        ap = bytes.fromhex("021122334455")
        beacon = struct.pack("<H", 0x0080) + bytes(2) + bytes((0xFF,) * 6) + ap + ap + bytes(2)
        beacon += bytes(12) + bytes((0, len(self.ssid))) + self.ssid
        pcap = struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 105)
        pcap += struct.pack("<IIII", 0, 0, len(beacon), len(beacon)) + beacon
        for frame in self.frames:
            pcap += struct.pack("<IIII", 0, 0, len(frame), len(frame)) + frame
        path = self.root / "beacon.cap"
        path.write_bytes(pcap)
        beacons = converter.extract_beacon_ssids(str(path))
        self.assertEqual(beacons, {"02:11:22:33:44:55": self.ssid.decode()})
        suggestions = suggest_cap_ssids([str(path)])
        self.assertEqual(suggestions[str(path)], self.ssid.decode())
        # 弹窗未填也不再拒收：后端按信标自动识别后转出可跑包文件。
        targets, notes = import_handshake_files([str(path)], self.root / "work2", self.root, {})
        self.assertEqual(len(targets), 1, notes)
        self.verify_hash(Path(targets[0].hash_file).read_text().splitlines()[0])

    def test_legacy_nonzero_mic_repaired_on_import(self):
        from modules.crack_services.hash_records import read_hash_records
        output = converter.write_22000(self.source, self.ssid.decode(), "02:11:22:33:44:55",
                                       self.root / "good.22000")
        fields = output.read_text().splitlines()[0].split("*")
        eapol = bytearray(bytes.fromhex(fields[7]))
        eapol[81:97] = b"\x11" * 16
        fields[7] = bytes(eapol).hex()
        legacy = self.root / "legacy.22000"
        legacy.write_text("*".join(fields) + "\n", encoding="ascii")
        with self.assertRaises(ValueError):
            read_hash_records(legacy)
        targets, notes = import_handshake_files([str(legacy)], self.root / "work3", self.root)
        self.assertEqual(len(targets), 1, notes)
        self.assertIn("清零", notes[0])
        repaired = Path(targets[0].hash_file).read_text().splitlines()[0]
        read_hash_records(Path(targets[0].hash_file))
        self.verify_hash(repaired)

    def test_garbage_22000_still_rejected(self):
        bad = self.root / "bad.22000"
        bad.write_text("not a hash line\n", encoding="ascii")
        targets, notes = import_handshake_files([str(bad)], self.root / "work4", self.root)
        self.assertFalse(targets)
        self.assertTrue(notes)


if __name__ == "__main__":
    unittest.main()
