"""本地转换合成数据回归，不读取用户包、不运行网络或破解。"""

import hashlib
import hmac
import os
from pathlib import Path
import struct
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from .conversion_capture import capture_records, signal_frame
from .handshake_conversion import ConversionRequest, _stem, run_conversion
from .hash_records import read_hash_records
from .hash_import import _convert_hccapx_record
from .export_package import _hccapx_record
from .test_input_regressions import synthetic_capture, ng_block


AP = bytes.fromhex("021122334455")
AP2 = bytes.fromhex("021122334466")


def beacon(ap=AP, ssid=None):
    """构造管理帧，SSID 默认与独立密码学夹具一致。"""
    if ssid is None:
        ssid = synthetic_capture()[2]
    return b"\x80\0\0\0" + bytes([255]) * 6 + ap + ap + bytes(14) + bytes((0, len(ssid))) + ssid


def packets(two=True, hidden=False):
    """两网络同 SSID、不同 BSSID，混合顺序用于拆分真实性测试。"""
    frames = synthetic_capture()[1]
    first = [beacon(ssid=b"" if hidden else None), *frames]
    return [item for pair in zip(first, [frame.replace(AP, AP2) for frame in first]) for item in pair] if two else first


def classic(frames, endian="<", nano=False):
    """具有非零精确时间戳的 PCAP。"""
    magic = 0xa1b23c4d if nano else 0xa1b2c3d4
    header = struct.pack(endian + "IHHIIII", magic, 2, 4, 0, 0, 65535, 105)
    return header + b"".join(struct.pack(endian + "IIII", 123, i + 17, len(f), len(f)) + f for i, f in enumerate(frames))


def pcapng(frames, endian="<", kind=6):
    """双接口、不同链路类型和时间精度；保留任意合法选项。"""
    shb = ng_block(0x0a0d0d0a, struct.pack(endian + "IHHq", 0x1a2b3c4d, 1, 0, -1), endian)
    blob = shb
    for link, resolution in ((105, 9), (127, 6)):
        opts = struct.pack(endian + "HH", 9, 1) + bytes((resolution, 0, 0, 0))
        opts += struct.pack(endian + "HHq", 14, 8, -9) + bytes(4)
        blob += ng_block(1, struct.pack(endian + "HHI", link, 0, 65535) + opts, endian)
    for index, frame in enumerate(frames):
        iface = index % 2 if kind != 3 else 0
        data = (b"\0\0\x08\0\0\0\0\0" if iface else b"") + frame
        if kind == 6:
            head = struct.pack(endian + "IIIII", iface, 2, index + 123, len(data), len(data))
        elif kind == 2:
            head = struct.pack(endian + "HHIIII", iface, 3, 2, index + 123, len(data), len(data))
        else:
            head = struct.pack(endian + "I", len(data))
        body = head + data + bytes(-len(data) % 4)
        if kind != 3:
            body += struct.pack(endian + "HH", 1, 4) + b"note" + bytes(4)
        blob += ng_block(kind, body, endian)
    return blob


def cancel_after_first_file(request, cancel, progress):
    """真实子进程在第一个发布事件后协作取消，验证 IPC 已提交结果。"""
    def receive(payload):
        progress(payload)
        if payload.get("phase") == "文件已保存":
            cancel.set()
    return run_conversion(request, cancel, receive)


class HandshakeConversionTests(unittest.TestCase):
    """验证真实输出内容、拒绝能力及每来源事务边界。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cancel = Event()

    def source(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def convert(self, paths, formats=("22000",), probe=False, progress=lambda _: None):
        return run_conversion(ConversionRequest(tuple(map(str, paths)), str(self.root / "out"), formats, probe), self.cancel, progress)

    def test_pcap_multinetwork_multiformat_exact_frames_and_hash_roundtrip(self):
        for endian, nano in (("<", False), (">", True)):
            original = classic(packets(), endian, nano)
            source = self.source("same.cap", original)
            result = self.convert([source], ("pcap", "22000", "hccapx"))
            self.assertEqual(result["state"], "completed", result)
            self.assertEqual(len(result["files"]), 6)
            expected = list(capture_records(source, lambda: None))
            for path in map(Path, result["files"]):
                if path.suffix == ".pcap":
                    records = list(capture_records(path, lambda: None))
                    aps = {signal_frame(row[4], row[5])[0] for row in records}
                    self.assertEqual(len(aps), 1)
                    ap = next(iter(aps))
                    self.assertEqual([r[3] for r in records], [r[3] for r in expected if signal_frame(r[4], r[5])[0] == ap])
                    self.assertEqual(records[0][2], expected[0][2])
                    hashes = read_hash_records(path.with_suffix(".22000"))
                    self.assertEqual({row[2] for row in hashes}, {ap})
                    hcx = path.with_suffix(".hccapx").read_bytes()
                    restored = [_convert_hccapx_record(hcx, at, at // 393 + 1)[0] for at in range(0, len(hcx), 393)]
                    self.assertEqual(restored, [row[0] for row in hashes])
            self.assertEqual(source.read_bytes(), original)

    def test_known_hash_content_still_matches_independent_mic(self):
        source = self.source("fixture.pcap", classic(packets(False)))
        result = self.convert([source])
        line = read_hash_records(Path(result["files"][0]))[0][0].split("*")
        mic, ap, sta, ssid, anonce, eapol = [bytes.fromhex(field) for field in line[2:8]]
        password = synthetic_capture()[3]
        pmk = hashlib.pbkdf2_hmac("sha1", password, ssid, 4096, 32)
        snonce = eapol[17:49]
        context = min(ap, sta) + max(ap, sta) + min(anonce, snonce) + max(anonce, snonce)
        kck = hmac.new(pmk, b"Pairwise key expansion\0" + context + b"\0", hashlib.sha1).digest()[:16]
        self.assertEqual(mic, hmac.new(kck, eapol, hashlib.sha1).digest()[:16])

    def test_cap_alias_single_and_dual_outputs_preserve_network_container_bytes(self):
        for suffix, endian, nano in (("cap", "<", False), ("pcap", ">", True)):
            source = self.source(f"networks.{suffix}", classic(packets(), endian, nano))
            original = source.read_bytes()
            expected = list(capture_records(source, lambda: None))
            probe = self.convert([source], probe=True)
            self.assertFalse(probe["sources"][0]["formats"]["cap"])
            for formats in (("cap",), ("cap", "pcap"), ("pcap", "cap")):
                result = self.convert([source], formats)
                self.assertEqual(result["state"], "completed", result)
                self.assertEqual(len(result["files"]), 2 * len(formats))
                for path in (Path(p) for p in result["files"] if p.endswith(".cap")):
                    rows = list(capture_records(path, lambda: None))
                    ap = signal_frame(rows[0][4], rows[0][5])[0]
                    selected = [r for r in expected if signal_frame(r[4], r[5])[0] == ap]
                    self.assertEqual(rows, selected)
                    self.assertEqual(path.read_bytes(), original[:24] + b"".join(r[3] for r in selected))
                    if "pcap" in formats:
                        matching = [Path(p) for p in result["files"] if p.endswith(".pcap")
                                    and signal_frame(next(capture_records(Path(p), lambda: None))[4], False)[0] == ap]
                        self.assertEqual(len(matching), 1)
                        self.assertEqual(path.read_bytes(), matching[0].read_bytes())
                self.assertEqual(source.read_bytes(), original)

    def test_cap_rejects_pcapng_and_hash_sources_without_fabricating_frames(self):
        seed = self.source("seed.pcap", classic(packets(False)))
        line = Path(self.convert([seed])["files"][0]).read_text().splitlines()[0]
        for name, data in (("raw.pcapng", pcapng(packets(False))),
                           ("hash.hc22000", (line + "\n").encode()),
                           ("hash.hccapx", _hccapx_record(line))):
            source = self.source(name, data)
            probe = self.convert([source], probe=True)
            self.assertEqual(probe["state"], "completed", probe)
            self.assertTrue(probe["sources"][0]["formats"]["cap"])
            result = self.convert([source], ("cap",))
            self.assertEqual(result["state"], "failed", result)
            self.assertIn("cap", result["sources"][0]["detail"])
            self.assertFalse(result["files"])
            self.assertEqual(source.read_bytes(), data)

    def test_distinct_sessions_and_pmkids_same_client_are_not_reduced_to_best(self):
        frames = synthetic_capture()[1]
        changed = []
        for frame in frames:
            data = bytearray(frame)
            # LLC + EAPOL header precede the descriptor's replay and nonce.
            data[41:49] = (int.from_bytes(data[41:49], "big") + 10).to_bytes(8, "big")
            if any(data[49:81]):
                data[49:81] = bytes(b ^ 0x55 for b in data[49:81])
            changed.append(bytes(data))
        pmkid_frames = []
        for value in (0x12, 0x34):
            data = bytearray(frames[0][:131])
            kde = b"\xdd\x14\x00\x0f\xac\x04" + bytes([value]) * 16
            data[34:36] = (95 + len(kde)).to_bytes(2, "big")
            data[129:131] = len(kde).to_bytes(2, "big")
            pmkid_frames.append(bytes(data) + kde)
        source = self.source("sessions.pcap", classic([beacon(), *frames, *changed, *pmkid_frames]))
        result = self.convert([source])
        self.assertEqual(result["state"], "completed", result)
        lines = [row[0].split("*") for row in read_hash_records(Path(result["files"][0]))]
        self.assertEqual(len(lines), 6)
        self.assertEqual({row[2] for row in lines if row[1] == "01"}, {"12" * 16, "34" * 16})
        self.assertEqual(len({row[6] for row in lines if row[1] == "02"}), 2)
        probe = self.convert([source], probe=True)
        self.assertTrue(probe["sources"][0]["formats"]["hccapx"])
        mixed = self.convert([source], ("hccapx", "22000", "cap"))
        self.assertEqual(mixed["state"], "partial")
        self.assertEqual(len(mixed["files"]), 2)
        self.assertEqual(mixed["sources"][0]["format_results"]["hccapx"]["status"], "skipped")

    def test_snaplen_records_preserve_lengths_and_usable_handshakes(self):
        frames = [b"short", *packets()]
        cap = bytearray(classic(frames))
        cap[36:40] = (len(frames[0]) + 4).to_bytes(4, "little")
        result = self.convert([self.source("short.pcap", cap)], ("pcap", "22000"))
        self.assertEqual(result["state"], "partial", result)
        self.assertEqual(len(result["files"]), 4)
        self.assertEqual(result["sources"][0]["capture_stats"]["skipped_short"], 1)
        frames = packets(False)
        for kind in (6, 2):
            ng = bytearray(pcapng(frames, kind=kind))
            offset = 0
            while int.from_bytes(ng[offset:offset + 4], "little") != kind:
                offset += int.from_bytes(ng[offset + 4:offset + 8], "little")
            at = offset + (8 if kind == 3 else 24)
            ng[at:at + 4] = (int.from_bytes(ng[at:at + 4], "little") + 4).to_bytes(4, "little")
            source = self.source(f"short-{kind}.pcapng", ng)
            result = self.convert([source], ("pcapng", "22000"))
            self.assertEqual(result["state"], "partial", result)
            self.assertEqual(Path(result["files"][0]).read_bytes(), ng)
            self.assertEqual(source.read_bytes(), ng)
        # SPB caplen is inferred from the interface snaplen, not its padded body.
        shb = ng_block(0x0a0d0d0a, struct.pack("<IHHq", 0x1a2b3c4d, 1, 0, -1))
        short = shb + ng_block(1, struct.pack("<HHI", 105, 0, 8))
        short += ng_block(3, struct.pack("<I", 100) + bytes(8))
        result = self.convert([self.source("spb.pcapng", short + pcapng(frames, kind=3))], ("pcapng", "22000"))
        self.assertEqual(result["state"], "partial", result)
        self.assertEqual(result["sources"][0]["capture_stats"]["skipped_short"], 1)

    def test_truncated_tail_retains_complete_prefix_with_exact_warning(self):
        for suffix, prefix, tails in (
                ("pcap", classic(packets()), (b"tail", struct.pack("<IIII", 1, 0, 16, 16) + bytes(12))),
                ("pcapng", pcapng(packets()), (b"tail", pcapng(packets())[-40:-1]))):
            if suffix == "pcapng":
                tails = (b"\x06\0", ng_block(6, struct.pack("<IIIII", 0, 0, 0, 16, 16) + bytes(16))[:-4])
            for tail in tails:
                source = self.source(f"tail.{suffix}", prefix + tail)
                probe = self.convert([source], probe=True)
                self.assertEqual(probe["state"], "partial", probe)
                self.assertFalse(probe["sources"][0]["formats"]["22000"])
                result = self.convert([source], (suffix, "22000"))
                self.assertEqual(result["state"], "partial", result)
                self.assertEqual(len(result["files"]), 4)
                row = result["sources"][0]
                self.assertEqual(row["capture_stats"]["truncated_tail"], 1)
                self.assertIn("跳过 1 条", row["detail"])
                for path in (Path(p) for p in result["files"] if p.endswith("." + suffix)):
                    stats = {}
                    records = list(capture_records(path, lambda: None, stats))
                    self.assertFalse(stats["warnings"])
                    self.assertEqual(len({signal_frame(r[4], r[5])[0] for r in records}), 1)
                self.assertEqual(source.read_bytes(), prefix + tail)

    def test_incomplete_eapol_never_fabricates_usable_evidence(self):
        frames = synthetic_capture()[1]
        for suffix, data in (("pcap", classic([beacon(), frames[0], frames[1][:-1]]) + b"tail"),
                             ("pcapng", pcapng([beacon(), frames[0], frames[1][:-1]]) + b"\x06\0")):
            source = self.source(f"incomplete.{suffix}", data)
            probe = self.convert([source], probe=True)
            self.assertTrue(probe["sources"][0]["formats"]["22000"])
            result = self.convert([source])
            self.assertEqual(result["state"], "failed", result)
            self.assertFalse(result["files"])
            self.assertTrue(result["sources"][0]["warnings"])
            self.assertNotIn("目录权限", result["sources"][0]["detail"])

    def test_usable_hashes_survive_unrelated_network_and_invalid_mic_candidate(self):
        frames = synthetic_capture()[1]
        bad = bytearray(frames[1])
        bad[113:129] = bytes(16)
        source = self.source("mixed.cap", classic([beacon(AP2), *packets(False), bytes(bad)]))
        probe = self.convert([source], probe=True)
        self.assertEqual(probe["state"], "partial", probe)
        self.assertFalse(probe["sources"][0]["formats"]["22000"])
        result = self.convert([source], ("22000", "cap"))
        self.assertEqual(result["state"], "partial", result)
        self.assertEqual(len(result["files"]), 3)
        hashes = [read_hash_records(Path(p)) for p in result["files"] if p.endswith(".22000")]
        self.assertEqual(len(hashes), 1)
        self.assertEqual({row[2] for row in hashes[0]}, {"02:11:22:33:44:55"})
        self.assertIn("1 个网络没有可用哈希", result["sources"][0]["detail"])

    def test_unsupported_message_flags_and_cancel_during_pair_enumeration(self):
        seed = self.source("seed.pcap", classic(packets(False)))
        line = Path(self.convert([seed])["files"][0]).read_text().splitlines()[0]
        for pair in ("01", "03", "80"):
            source = self.source("flags.22000", (line[:-2] + pair + "\n").encode())
            result = self.convert([source], ("hccapx",))
            self.assertEqual(result["state"], "failed", result)
            self.assertFalse(result["files"])
        from . import handshake_conversion as engine
        original = engine.iter_22000_lines
        def cancelling(*args):
            for line in original(*args):
                self.cancel.set()
                yield line
        with patch.object(engine, "iter_22000_lines", side_effect=cancelling):
            result = self.convert([seed])
        self.assertEqual(result["state"], "cancelled", result)
        self.assertFalse(result["files"])
        self.assertFalse(list((self.root / "out").glob(".conversion-*")))

    def test_pcapng_interfaces_timestamps_options_sections_and_all_packet_types(self):
        for kind in (6, 2, 3):
            blob = pcapng(packets(), "<", kind) + pcapng(packets(), ">", kind)
            source = self.source("multi.pcapng", blob)
            result = self.convert([source], ("pcapng", "22000", "hccapx"))
            self.assertEqual(result["state"], "completed", result)
            original = list(capture_records(source, lambda: None))
            for path in (Path(p) for p in result["files"] if p.endswith(".pcapng")):
                rows = list(capture_records(path, lambda: None))
                ap = signal_frame(rows[0][4], rows[0][5])[0]
                expected = [row for row in original if signal_frame(row[4], row[5])[0] == ap]
                self.assertEqual(rows, expected)
            self.assertEqual(source.read_bytes(), blob)

    def test_hash_inputs_group_exact_dedup_distinct_records_and_same_ap_different_ssid(self):
        source = self.source("seed.pcap", classic(packets(False)))
        lines = Path(self.convert([source])["files"][0]).read_text().splitlines()
        other_ap = lines[0].replace(AP.hex(), AP2.hex())
        fields = lines[0].split("*")
        fields[5] = b"other".hex()
        different_name = "*".join(fields)
        native = self.source("native.hc22000", ("\n".join([*lines, lines[0], other_ap, different_name]) + "\n").encode())
        result = self.convert([native], ("22000", "hccapx"))
        self.assertEqual(result["state"], "completed", result)
        self.assertEqual(len(result["files"]), 6)
        self.assertEqual(sum(len(read_hash_records(Path(p))) for p in result["files"] if p.endswith(".22000")), 4)
        hcx = self.source("native.hccapx", b"".join(_hccapx_record(line) for line in lines))
        converted = self.convert([hcx], ("22000", "hccapx"))
        self.assertEqual(converted["state"], "completed", converted)
        self.assertEqual(Path(converted["files"][0]).read_text().splitlines(), lines)

    def test_pmkid_supported_format_survives_other_capability_rejection(self):
        line = f"WPA*01*{'12' * 16}*{AP.hex()}*0266778899aa*74657374***\n"
        source = self.source("pmkid.22000", line.encode())
        probe = self.convert([source], probe=True)
        reasons = probe["sources"][0]["formats"]
        self.assertFalse(reasons["22000"])
        self.assertTrue(all(reasons[key] for key in ("hccapx", "pcap", "pcapng")))
        for fmt in ("hccapx", "pcap", "pcapng"):
            result = self.convert([source], ("22000", fmt))
            self.assertEqual(result["state"], "partial")
            self.assertEqual(len(result["files"]), 1)
            self.assertEqual(Path(result["files"][0]).read_text(), line)
            self.assertEqual(result["sources"][0]["format_results"][fmt]["status"], "skipped")

    def test_hidden_network_raw_only_and_safe_naming_collision(self):
        source = self.source("_CON.backup.pcap", classic(packets(False, True)))
        probe = self.convert([source], probe=True)
        self.assertTrue(probe["sources"][0]["formats"]["22000"])
        first = self.convert([source], ("pcap",))
        second = self.convert([source], ("pcap",))
        self.assertEqual(first["state"], "completed", first)
        self.assertEqual(first["sources"][0]["output_dir"], second["sources"][0]["output_dir"])
        self.assertEqual(first["files"], second["files"])
        self.assertEqual(Path(first["sources"][0]["output_dir"]).name, "_CON.backup")
        self.assertEqual(Path(first["files"][0]).name, "隐藏信号.pcap")
        for name in ("NUL.txt", "COM1.foo", "a<>:?*b", "x" * 200, ".. "):
            stem = _stem(name)
            self.assertTrue(stem)
            self.assertLessEqual(len(stem), 48)
            self.assertFalse(any(c in stem for c in '<>:"/\\|?*'))

    def test_exact_windows_names_same_stems_and_sanitized_collisions(self):
        line = f"WPA*01*{'12' * 16}*{AP.hex()}*0266778899aa*74657374***"
        lines = []
        for name in ("a?b", "a*b", "A_B", "NUL.txt", "CONIN$", "COM\u00b9"):
            fields = line.split("*")
            fields[5] = name.encode().hex()
            lines.append("*".join(fields))
        source = self.source("one/same.22000", ("\n".join(lines) + "\n").encode())
        other = self.source("two/same.hc22000", source.read_bytes())
        result = self.convert([source, other])
        self.assertEqual(result["state"], "completed", result)
        directories = [r["output_dir"] for r in result["sources"]]
        self.assertEqual(len(set(directories)), 1)
        self.assertTrue(all(Path(p).name == "same" for p in directories))
        repeated = self.convert([other, source])
        self.assertEqual([r["output_dir"] for r in repeated["sources"]], directories[::-1])
        names = [Path(p).name for p in result["sources"][0]["files"]]
        self.assertEqual(set(names), {"A_B.22000", "a_b (2).22000", "a_b (3).22000",
                                      "_NUL.txt.22000", "_CONIN$.22000", "_COM\u00b9.22000"})
        self.assertEqual(len({name.casefold() for name in names}), 6)
        self.assertTrue(all(Path(p).is_file() for p in result["files"]))

    def test_real_process_cancel_timeout_and_resource_cleanup(self):
        import multiprocessing
        import threading
        from .wordlist_process import ProcessCancellation, run_isolated
        source = self.source("large.pcap", classic([beacon()] * 100000))
        request = ConversionRequest((str(source),), str(self.root / "out"), ("pcap",))
        cancel = ProcessCancellation()
        def progress(payload):
            if payload.get("current") == 0 and payload.get("total") == 1:
                cancel.set()
        result = run_isolated(request, cancel, progress, run_conversion)
        self.assertEqual(result["state"], "cancelled", result)
        self.assertFalse(result["files"])
        request = ConversionRequest((str(source),), str(self.root / "out"), ("pcap",), timeout_seconds=0.001)
        with self.assertRaises(TimeoutError):
            run_isolated(request, ProcessCancellation(), lambda _: None, run_conversion)
        self.assertFalse(list((self.root / "out").glob(".conversion-*")))
        self.assertFalse([p for p in multiprocessing.active_children() if p.name == "WinBoxWordlist"])
        self.assertFalse([t for t in threading.enumerate() if t.name == "WinBoxWordlistSupervisor"])

    def test_explicit_input_hash_group_and_pair_budgets(self):
        from . import handshake_conversion as engine
        source = self.source("budget.pcap", classic(packets()))
        with patch.object(engine, "MAX_GROUPS", 1):
            self.assertEqual(self.convert([source])["state"], "failed")
        with patch.object(engine, "MAX_HASH_BYTES", 100):
            result = self.convert([source])
            self.assertEqual(result["state"], "failed", result)
            self.assertFalse(result["files"])
        source = self.source("pairs.pcap", classic([beacon(), *([synthetic_capture()[1][0]] * 65)]))
        self.assertEqual(self.convert([source])["state"], "failed")
        with self.assertRaises(ValueError):
            self.convert([source] * 1001)

    def test_malformed_truncated_unsupported_and_limits_never_succeed(self):
        cap = classic(packets(False))
        ng = pcapng(packets(False))
        bad_length = cap + struct.pack("<IIII", 1, 0, 65536, 1)
        for name, data in (("truncated.pcap", cap[:27]), ("bad-length.pcap", bad_length),
                           ("bad.pcapng", ng[:27]), ("unknown.pcapng", ng + ng_block(1234, b"")),
                           ("old.hccap", b"x" * 400), ("bad.22000", b"\xff"),
                           ("empty.22000", b""), ("broken.hccapx", b"HCPX")):
            with self.subTest(name=name):
                result = self.convert([self.source(name, data)])
                self.assertEqual(result["state"], "failed", result)
                self.assertFalse(result["files"])
        with patch("modules.crack_services.conversion_capture.MAX_RECORDS", 2):
            result = self.convert([self.source("limit.cap", cap)])
            self.assertEqual(result["state"], "failed", result)
        self.assertFalse(list((self.root / "out").iterdir()))

    def test_mixed_batch_per_file_rejects_and_retains_success(self):
        first = self.source("a/same.pcap", classic(packets(False)))
        second = self.source("b/same.pcap", classic(packets(False)))
        bad = self.source("bad.22000", b"bad")
        result = self.convert([first, bad, second], ("pcap", "22000"))
        self.assertEqual(result["state"], "partial", result)
        self.assertEqual([r["status"] for r in result["sources"]], ["completed", "failed", "completed"])
        self.assertEqual(len(set(r["output_dir"] for r in result["sources"] if r["output_dir"])), 1)
        self.assertEqual(len(result["files"]), 2)
        self.assertTrue(all(Path(p).is_file() for p in result["files"]))

    def test_cancel_after_commit_keeps_prior_outputs_and_removes_staging(self):
        first = self.source("a.pcap", classic(packets(False)))
        second = self.source("b.pcap", classic(packets(False)))
        def progress(value):
            if value.get("source_result", {}).get("status") == "completed":
                self.cancel.set()
        result = self.convert([first, second], progress=progress)
        self.assertEqual(result["state"], "cancelled", result)
        self.assertEqual(len(result["files"]), 1)
        self.assertTrue(Path(result["files"][0]).is_file())
        self.assertFalse(list((self.root / "out").glob(".conversion-*")))

    def test_source_mutation_disk_failure_timeout_and_cancel_before_start(self):
        source = self.source("a.pcap", classic(packets(False)))
        from . import handshake_conversion as engine
        original = engine._prepare
        def changed(*args):
            value = original(*args)
            source.write_bytes(source.read_bytes() + b"tail")
            return value
        with patch.object(engine, "_prepare", side_effect=changed):
            result = self.convert([source])
            self.assertEqual(result["state"], "failed")
        source.write_bytes(classic(packets(False)))
        with patch("modules.crack_services.handshake_conversion.os.replace", side_effect=OSError("synthetic disk full")):
            result = self.convert([source])
            self.assertEqual(result["state"], "failed")
        result = run_conversion(ConversionRequest((str(source),), str(self.root / "out"), timeout_seconds=0), self.cancel, lambda _: None)
        self.assertEqual(result["state"], "failed")
        self.cancel.set()
        result = self.convert([source])
        self.assertEqual(result["state"], "cancelled")
        self.assertFalse(list((self.root / "out").rglob("*.22000")))

    def test_frame_addresses_not_substrings_wds_fragment_protected_qos(self):
        frame = synthetic_capture()[1][0]
        self.assertEqual(signal_frame(frame, False)[0], "02:11:22:33:44:55")
        for flags in (0x0308, 0x4208, 0x0608, 0x8208):
            self.assertIsNone(signal_frame(struct.pack("<H", flags) + frame[2:], False))
        unrelated = b"\x08\x02" + frame[2:24] + b"payload" + AP + frame[24:]
        self.assertIsNone(signal_frame(unrelated, False))
        qos = b"\x88\x02" + frame[2:24] + bytes(2) + frame[24:]
        self.assertEqual(signal_frame(qos, False)[0], "02:11:22:33:44:55")
        self.assertIsNone(signal_frame(qos[:24] + b"\x80\0" + qos[26:], False))

    def test_linktype_interface_and_option_errors_are_not_silently_skipped(self):
        blob = pcapng(packets(False))
        malformed = blob[:28] + ng_block(1, struct.pack("<HHI", 105, 0, 65535) + struct.pack("<HH", 1, 99))
        for data in (blob.replace(struct.pack("<HHI", 127, 0, 65535), struct.pack("<HHI", 1, 0, 65535)), malformed):
            result = self.convert([self.source("bad.pcapng", data)], ("pcapng",))
            self.assertEqual(result["state"], "failed", result)

    def test_replace_merges_directory_preserving_unrelated_formats_and_legacy_outputs(self):
        source = self.source("keep.cap", classic(packets(False)))
        legacy = self.source("out/keep/user.txt", b"legacy user original")
        first = self.convert([source], ("cap",))
        directory = Path(first["sources"][0]["output_dir"])
        sentinel = directory / "unknown.bin"
        sentinel.write_bytes(b"unknown user original")
        hashed = self.source("out/keep__948173e3d984575a4b043cc5/old.cap", b"old hashed output")
        second = self.convert([source], ("22000", "pcap"))
        old = {p: p.read_bytes() for p in (legacy, sentinel, hashed, *map(Path, second["files"]))}
        source.write_bytes(classic(packets(False) + [beacon()]))
        third = self.convert([source], ("cap",))
        fourth = self.convert([source], ("cap",))
        self.assertEqual({r["sources"][0]["output_dir"] for r in (first, second, third, fourth)}, {str(directory)})
        self.assertEqual(first["files"], third["files"])
        self.assertEqual(first["files"], fourth["files"])
        self.assertEqual(Path(first["files"][0]).read_bytes(), source.read_bytes())
        self.assertEqual({p: p.read_bytes() for p in old}, old)
        self.assertEqual(len(list(directory.iterdir())), 5)

    def test_all_formats_mixed_containers_skip_only_unsupported(self):
        from .handshake_conversion import FORMATS
        sources = [self.source("one.cap", classic(packets(False))),
                   self.source("two.pcapng", pcapng(packets(False)))]
        result = self.convert(sources, FORMATS)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(len(result["files"]), 7)
        for row, skipped in zip(result["sources"], (("pcapng",), ("cap", "pcap"))):
            self.assertEqual({fmt for fmt, value in row["format_results"].items() if value["status"] == "skipped"}, set(skipped))
            self.assertTrue(all("当前暂不支持此转换" in row["format_results"][fmt]["reason"] for fmt in skipped))

    def test_failed_network_publish_keeps_other_networks_and_formats(self):
        source = self.source("publish.cap", classic(packets()))
        original = os.replace
        def failing(src, dest):
            if Path(src).suffix == ".cap" and not Path(src).stem.endswith(" (2)"):
                raise OSError("injected publish failure")
            return original(src, dest)
        with patch("modules.crack_services.handshake_conversion.os.replace", side_effect=failing):
            result = self.convert([source], ("cap", "22000"))
        self.assertEqual(result["state"], "partial")
        self.assertEqual(len(result["files"]), 3)
        outcomes = result["sources"][0]["format_results"]
        self.assertEqual(outcomes["cap"]["status"], "failed")
        self.assertEqual(outcomes["22000"]["status"], "completed")
        self.assertTrue(all(Path(p).is_file() for p in result["files"]))

    def test_format_write_failure_keeps_other_formats(self):
        source = self.source("write.cap", classic(packets(False)))
        previous = self.convert([source], ("hccapx",))
        old = Path(previous["files"][0])
        old.write_bytes(b"previous target bytes")
        original = Path.open
        def failing(path, *args, **kwargs):
            if path.suffix == ".hccapx" and args and args[0] == "xb":
                raise OSError("injected format write failure")
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", failing):
            result = self.convert([source], ("cap", "hccapx", "22000"))
        self.assertEqual(result["state"], "partial")
        self.assertEqual([Path(p).suffix for p in result["files"]], [".cap", ".22000"])
        self.assertEqual(result["sources"][0]["format_results"]["hccapx"]["status"], "failed")
        self.assertEqual(old.read_bytes(), b"previous target bytes")

    def test_exact_target_replace_includes_competing_regular_file(self):
        source = self.source("race.cap", classic(packets(False)))
        original = os.replace
        competing = []
        def racing(src, dest):
            if not competing:
                competing.append(Path(dest))
                Path(dest).write_bytes(b"external original")
            return original(src, dest)
        with patch("modules.crack_services.handshake_conversion.os.replace", side_effect=racing):
            result = self.convert([source], ("cap",))
        self.assertEqual(result["state"], "completed")
        self.assertEqual(competing[0].read_bytes(), source.read_bytes())
        self.assertEqual(Path(result["files"][0]), competing[0])

    def test_later_malformed_or_all_unsupported_never_changes_existing_outputs(self):
        source = self.source("same.cap", classic(packets(False)))
        first = self.convert([source], ("cap",))
        old = Path(first["files"][0])
        original = old.read_bytes()
        before = set((self.root / "out").rglob("*"))
        unsupported = self.convert([source], ("pcapng",))
        self.assertEqual(unsupported["state"], "failed")
        self.assertFalse(unsupported["sources"][0]["output_dir"])
        source.write_bytes(b"broken")
        self.assertEqual(self.convert([source])["state"], "failed")
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual(set((self.root / "out").rglob("*")), before)

    def test_cancellation_within_source_retains_paths_and_format_outcomes_over_ipc(self):
        from .wordlist_process import ProcessCancellation, run_isolated
        source = self.source("cancel.cap", classic(packets()))
        request = ConversionRequest((str(source),), str(self.root / "out"), ("cap", "22000"))
        events = []
        result = run_isolated(request, ProcessCancellation(), events.append, cancel_after_first_file)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(len(result["files"]), 1)
        row = result["sources"][0]
        self.assertEqual(row["format_results"]["cap"]["status"], "cancelled")
        self.assertEqual(row["format_results"]["22000"]["status"], "not_started")
        self.assertTrue(Path(result["files"][0]).is_file())
        committed = [p["source_result"]["files"] for p in events if p.get("phase") == "文件已保存"]
        self.assertEqual(committed, [result["files"]])
        self.assertFalse(list((self.root / "out").glob(".conversion-*")))

    def test_programming_error_is_not_reported_as_success_and_commits_survive(self):
        source = self.source("internal.cap", classic(packets(False)))
        from . import handshake_conversion as engine
        original = engine._publish_file
        events = []
        def failing(staged, *args):
            if staged.suffix == ".22000":
                raise TypeError("injected programming defect")
            return original(staged, *args)
        with patch.object(engine, "_publish_file", side_effect=failing), self.assertRaises(TypeError):
            self.convert([source], ("cap", "22000"), progress=events.append)
        final = events[-1]["source_result"]
        self.assertEqual(final["status"], "failed")
        self.assertEqual(final["format_results"]["22000"]["status"], "failed")
        self.assertEqual(len(final["files"]), 1)
        self.assertTrue(Path(final["files"][0]).is_file())

    def test_preflight_does_not_create_output_root(self):
        source = self.source("probe.cap", classic(packets(False)))
        self.assertEqual(self.convert([source], probe=True)["state"], "completed")
        self.assertFalse((self.root / "out").exists())

    def test_same_batch_names_are_stable_across_input_order_and_formats(self):
        for hidden in (False, True):
            source = self.source("中文目录/来源.cap", classic(packets(hidden=hidden)))
            formats = ("cap", "pcap") if hidden else ("cap", "pcap", "22000", "hccapx")
            first = self.convert([source], formats)
            name = "隐藏信号" if hidden else synthetic_capture()[2].decode("utf-8").strip()
            self.assertEqual(Path(first["sources"][0]["output_dir"]).name, "来源")
            self.assertEqual({Path(p).name for p in first["files"]},
                             {f"{stem}.{fmt}" for stem in (name, name + " (2)") for fmt in formats})
            for path in (Path(p) for p in first["files"] if p.endswith(".cap")):
                rows = list(capture_records(path, lambda: None))
                expected = AP2 if path.stem.endswith(" (2)") else AP
                self.assertEqual({signal_frame(r[4], r[5])[0].replace(":", "") for r in rows}, {expected.hex()})
            source.write_bytes(classic(list(reversed(packets(hidden=hidden)))))
            second = self.convert([source], formats[::-1])
            self.assertEqual(set(first["files"]), set(second["files"]))

    def test_literal_hashlike_ssid_and_readable_suffix_collision_are_preserved(self):
        names = ("__hidden__", "net__948173e3d984575a4b043cc5", "net_A4BA70AB34A4", "net_7285C4888AFB",
                 "same", "same", "same (2)", "network-0")
        frames = [beacon(bytes([2, 0, 0, 0, 0, i]), name.encode()) for i, name in enumerate(names)]
        source = self.source("literal.cap", classic(frames))
        result = self.convert([source], ("cap",))
        self.assertEqual(len(result["files"]), len(names))
        self.assertEqual({Path(p).stem for p in result["files"]},
                         {*names[:4], "same", "same (2)", "same (2) (2)", "network-0"})

    def test_cancel_write_and_replace_failure_preserve_existing_target_bytes(self):
        from . import handshake_conversion as engine
        source = self.source("keep.cap", classic(packets(False)))
        first = self.convert([source], ("cap", "hccapx", "22000"))
        old = {Path(p): Path(p).read_bytes() for p in first["files"]}
        source.write_bytes(classic(packets(False) + [beacon()]))
        publish = engine._publish_file
        def cancelling(*args):
            self.cancel.set()
            return publish(*args)
        with patch.object(engine, "_publish_file", side_effect=cancelling):
            self.assertEqual(self.convert([source], ("cap",))["state"], "cancelled")
        self.cancel.clear()
        with patch.object(engine.os, "replace", side_effect=OSError("injected replace failure")):
            result = self.convert([source], ("cap",))
            self.assertEqual(result["state"], "failed")
            self.assertFalse(result["files"])
        with patch.object(engine, "_hccapx_record", side_effect=OSError("injected preflight failure")):
            self.assertEqual(self.convert([source], ("hccapx",))["state"], "failed")
        self.assertEqual({p: p.read_bytes() for p in old}, old)
        self.assertFalse(list((self.root / "out").glob(".conversion-*")))

    def test_input_path_and_hardlink_aliases_are_never_replaced(self):
        name = synthetic_capture()[2].decode("utf-8").strip()
        original = classic(packets(False))
        source = self.source(f"out/{name}/{name}.cap", original)
        result = self.convert([source], ("cap",))
        self.assertEqual(result["state"], "failed")
        self.assertIn("输入来源", result["sources"][0]["detail"])
        self.assertEqual(source.read_bytes(), original)
        producer = self.source("later.cap", original + b"tail")
        later = self.source(f"out/later/{name}.cap", original)
        result = self.convert([producer, later], ("cap",))
        self.assertEqual(result["sources"][0]["status"], "failed")
        self.assertEqual(later.read_bytes(), original)
        linked_source = self.source("linked.cap", original)
        target = self.root / "out" / "linked" / f"{name}.cap"
        target.parent.mkdir()
        os.link(later, target)
        result = self.convert([linked_source, later], ("cap",))
        self.assertEqual(result["sources"][0]["status"], "failed")
        self.assertIn("别名", result["sources"][0]["detail"])
        self.assertTrue(target.samefile(later))
        self.assertEqual(later.read_bytes(), original)

    def test_same_stem_sources_merge_different_containers_and_replace_latest(self):
        first = self.source("one/same.cap", classic(packets(False)))
        second = self.source("two/same.pcapng", pcapng(packets(False)))
        latest = self.source("three/same.cap", classic(packets(False) + [beacon()]))
        result = self.convert([first, second, latest], ("cap", "pcap", "pcapng", "22000", "hccapx"))
        self.assertEqual(result["state"], "partial")
        self.assertEqual(len(result["files"]), 5)
        directory = self.root / "out" / "same"
        self.assertEqual({Path(p).parent for p in result["files"]}, {directory})
        self.assertEqual(len(list(directory.iterdir())), 5)
        for path in map(Path, result["files"]):
            if path.suffix in (".cap", ".pcap"):
                self.assertEqual(path.read_bytes(), latest.read_bytes())
            elif path.suffix == ".pcapng":
                self.assertEqual(path.read_bytes(), second.read_bytes())

    def test_cancel_after_replace_keeps_commit_and_untouched_existing_targets(self):
        source = self.source("cancel-existing.cap", classic(packets()))
        first = self.convert([source], ("cap", "22000"))
        old = {Path(p): b"old target " + str(i).encode() for i, p in enumerate(first["files"])}
        for path, content in old.items():
            path.write_bytes(content)
        def cancelling(payload):
            if payload.get("phase") == "文件已保存":
                self.cancel.set()
        result = self.convert([source], ("cap", "22000"), progress=cancelling)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(len(result["files"]), 1)
        saved = Path(result["files"][0])
        self.assertNotEqual(saved.read_bytes(), old[saved])
        self.assertTrue(list(capture_records(saved, lambda: None)))
        self.assertEqual({p: p.read_bytes() for p in old if p != saved}, {p: b for p, b in old.items() if p != saved})

    def test_existing_target_directory_is_rejected_and_unrelated_hardlink_is_detached(self):
        source = self.source("types.cap", classic(packets(False)))
        name = synthetic_capture()[2].decode("utf-8").strip()
        directory = self.root / "out" / "types"
        target = directory / f"{name}.cap"
        target.mkdir(parents=True)
        sentinel = target / "user.txt"
        sentinel.write_bytes(b"unchanged")
        self.assertEqual(self.convert([source], ("cap",))["state"], "failed")
        self.assertEqual(sentinel.read_bytes(), b"unchanged")
        unrelated = self.source("unrelated.txt", b"unrelated original")
        linked = directory / f"{name}.pcap"
        os.link(unrelated, linked)
        self.assertEqual(self.convert([source], ("pcap",))["state"], "completed")
        self.assertEqual(unrelated.read_bytes(), b"unrelated original")
        self.assertFalse(linked.samefile(unrelated))
        self.assertEqual(linked.read_bytes(), source.read_bytes())

    def test_reparse_output_root_source_directory_and_file_are_rejected(self):
        source = self.source("links.cap", classic(packets(False)))
        first = self.convert([source], ("cap",))
        directory = Path(first["sources"][0]["output_dir"])
        output = Path(first["files"][0])
        original = output.read_bytes()
        real = Path.is_symlink
        for target in (self.root / "out", directory, output):
            with self.subTest(target=target), patch.object(Path, "is_symlink", lambda p: p == target or real(p)):
                if target == self.root / "out":
                    with self.assertRaises(ValueError):
                        self.convert([source], ("cap",))
                else:
                    result = self.convert([source], ("cap",))
                    self.assertEqual(result["state"], "failed")
                    self.assertFalse(result["files"])
            self.assertEqual(output.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
