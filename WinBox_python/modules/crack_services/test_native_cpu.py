"""原生 CPU 密码学、取消与恢复回归，仅使用固定合成记录。"""

import json
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread, enumerate as threads
from unittest.mock import patch

from Cryptodome.Hash import HMAC, MD5, SHA1
from Cryptodome.Protocol.KDF import PBKDF2

from .hashcat_runner import HashcatPlan
from .native_cpu_runner import (
    CpuUnsupportedError, NativeCpuRunner, benchmark_cpu, dictionary_candidate, load_cpu_records,
    verify_candidate, worker_count,
)


def fixture(password=b"password", version=0, pair=0):
    """以独立 Cryptodome 实现生成固定 IEEE SSID 的 P/H 校验记录。"""
    ssid = b"IEEE"
    ap, sta = bytes.fromhex("021122334455"), bytes.fromhex("0266778899aa")
    pmk = PBKDF2(password, ssid, 32, count=4096, hmac_hash_module=SHA1)
    if password == b"password":
        assert pmk.hex() == "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e"
    if not version:
        digest = HMAC.new(pmk, b"PMK Name" + ap + sta, SHA1).digest()[:16]
        return f"WPA*01*{digest.hex()}*{ap.hex()}*{sta.hex()}*{ssid.hex()}***\n"
    # Reverse nonce ordering relative to MAC ordering to exercise both sorts.
    anonce, snonce = bytes(range(32, 64)), bytes(range(32))
    context = ap + sta + snonce + anonce
    ptk = b"".join(HMAC.new(pmk, b"Pairwise key expansion\0" + context + bytes([i]), SHA1).digest()
                   for i in range(4))[:64]
    eapol = bytearray(b"\x02\x03\x00\x63" + bytes(99))
    eapol[4] = 254 if version == 1 else 2
    eapol[5:7] = (0x108 | version).to_bytes(2, "big")
    eapol[9:17] = (7).to_bytes(8, "big")
    eapol[17:49] = snonce
    eapol[97:99] = (4).to_bytes(2, "big")
    eapol[99:] = b"test"
    mic = HMAC.new(ptk[:16], bytes(eapol), MD5 if version == 1 else SHA1).digest()[:16]
    return f"WPA*02*{mic.hex()}*{ap.hex()}*{sta.hex()}*{ssid.hex()}*{anonce.hex()}*{eapol.hex()}*{pair:02x}\n"


class NativeCpuTests(unittest.TestCase):
    """执行真实 CPU 内核，阻止外部进程，并检查任务拥有的线程退出。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.hash = self.root / "input.22000"
        self.dictionary = self.root / "dict.txt"
        self.hash.write_text(fixture(), encoding="ascii")
        self.dictionary.write_bytes(b"incorrect\npassword\n")
        self.plan = HashcatPlan(hash_file=str(self.hash), dictionaries=(str(self.dictionary),),
                                cpu_only=True, cpu_threads=2, session_dir=self.root / "session")
        self.progress, self.messages = [], []
        self.runner = NativeCpuRunner(self.plan, self.progress.append,
                                      lambda text, level: self.messages.append(text))
        self.no_process = patch("subprocess.Popen", side_effect=AssertionError("No external process"))
        self.no_process.start()
        self.addCleanup(self.no_process.stop)

    def tearDown(self):
        self.assertFalse([t.name for t in threads() if t.name.startswith(("WinBoxCPU_", "WinBoxCPUBench_"))])

    def test_known_pmkid_and_eapol_correct_and_wrong_passwords(self):
        for version, pair in ((0, 0), (1, 0), (1, 2), (2, 0), (2, 2)):
            with self.subTest(version=version, pair=pair):
                self.hash.write_text(fixture(version=version, pair=pair), encoding="ascii")
                records = load_cpu_records(self.hash)
                self.assertTrue(verify_candidate(b"password", records))
                self.assertFalse(verify_candidate(b"incorrect", records))
                result = self.runner.run()
                self.assertEqual(result.get("password"), "password", result)
                self.assertFalse(result["exhausted"])
                self.assertNotIn("password", " ".join(self.messages))

    def test_unsupported_pair_fails_fast_as_deterministic_error(self):
        self.hash.write_text(fixture(version=2, pair=0x82), encoding="ascii")
        with self.assertRaises(CpuUnsupportedError):
            load_cpu_records(self.hash)
        result = self.runner.run()
        self.assertTrue(result["unsupported_cpu"])
        self.assertFalse(result["retry_allowed"])
        self.assertIn("0x82", result["error"])
        self.assertNotIn("自动恢复", result["error"])

    def test_existing_capture_conversion_fixture(self):
        from .test_input_regressions import synthetic_capture
        from modules.capture_services.openwrt.result_converter import write_22000
        cap, _, ssid, password = synthetic_capture()
        source = self.root / "fixture.cap"
        source.write_bytes(cap)
        write_22000(source, ssid.decode(), "02:11:22:33:44:55", self.hash)
        records = load_cpu_records(self.hash)
        self.assertEqual(len(records), 2)
        self.assertTrue(verify_candidate(password, records))
        self.assertFalse(verify_candidate(b"wrong-password", records))

    def test_exhaustion_checkpoint_resume_and_dictionary_change(self):
        self.dictionary.write_bytes(b"incorrect\nshort\n")
        self.assertTrue(self.runner.run()["exhausted"])
        self.assertEqual(self.progress[-1]["current"], self.dictionary.stat().st_size)
        self.assertGreater(self.progress[-1]["average_speed"], 0)
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=AssertionError("already checked")):
            self.assertTrue(NativeCpuRunner(self.plan).run()["exhausted"])
        self.dictionary.write_bytes(b"incorrect\npassword\n")
        self.assertTrue(NativeCpuRunner(self.plan).run()["exhausted"])
        self.plan.session_dir = self.root / "new-attempt"
        self.assertTrue(NativeCpuRunner(self.plan).run()["cracked"])
        self.assertFalse(list(self.plan.session_dir.glob("*.tmp")))

    def test_byte_eta_and_candidate_speed_use_only_current_run_work(self):
        self.plan.cpu_threads = 1
        self.dictionary.write_bytes(b"incorrect\n" * 12)
        with patch("modules.crack_services.native_cpu_runner.time.monotonic", return_value=100) as clock:
            def verify(_password, _records):
                clock.return_value += 1
                return False

            with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify):
                self.assertTrue(self.runner.run()["exhausted"])
        measured = next(p for p in self.progress if p["current"] == 40)
        self.assertEqual((measured["total"], measured["eta"]), (120, "00:00:08"))
        self.assertEqual((measured["speed"], measured["average_speed"]), ("1.0 candidates/s", 1))
        self.assertEqual((measured["counter_unit"], measured["speed_unit"]), ("bytes", "candidates/s"))
        self.assertEqual(self.progress[-1]["eta"], "00:00:00")

    def test_cancel_before_start_and_at_final_progress(self):
        self.runner.request_stop()
        self.assertTrue(self.runner.run()["cancelled"])
        for data in (b"password\n", b"incorrect\n"):
            self.dictionary.write_bytes(data)
            runner = NativeCpuRunner(self.plan)
            runner._progress = lambda p: runner.request_stop() if p["current"] == len(data) else None
            result = runner.run()
            self.assertTrue(result.get("cancelled"), result)
            self.assertFalse(result["exhausted"])
            self.assertFalse(list(self.plan.session_dir.glob("*.exhausted")))

    def test_cancel_in_flight_replays_uncommitted_batch(self):
        entered, release = Event(), Event()
        original = verify_candidate
        def held(password, records):
            entered.set()
            if not release.wait(2):
                raise TimeoutError("test gate")
            return original(password, records)
        results = []
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=held):
            worker = Thread(target=lambda: results.append(self.runner.run()))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.runner.request_stop()
            finally:
                release.set()
                worker.join(3)
            self.assertFalse(worker.is_alive())
        self.assertTrue(results[0]["cancelled"])
        self.assertTrue(NativeCpuRunner(self.plan).run()["cracked"])

    def test_cancel_after_computed_batch_commits_safe_offset_before_gui_report(self):
        self.plan.cpu_threads = 1
        candidates = [f"wrong-{i:03d}".encode() for i in range(12)]
        self.dictionary.write_bytes(b"\n".join(candidates) + b"\n")
        verified = []
        original = verify_candidate
        def verify(password, records):
            result = original(password, records)
            verified.append(password)
            if len(verified) == 8:
                self.runner.request_stop()
            return result
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify):
            result = self.runner.run()
        self.assertTrue(result["cancelled"])
        self.assertFalse(result["exhausted"])
        checkpoint = next(self.plan.session_dir.glob("cpu-*.json"))
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        self.assertEqual(saved["checked"], 8)
        self.assertEqual(saved["offset"], sum(len(c) + 1 for c in candidates[:8]))
        self.assertLess(self.progress[-1]["current"], saved["offset"])
        verified.clear()
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify):
            self.assertTrue(NativeCpuRunner(self.plan).run()["exhausted"])
        self.assertEqual(verified, candidates[8:])

    def test_completed_dictionary_not_recomputed_when_later_dictionary_cancelled(self):
        first = self.root / "first.txt"
        first.write_bytes(b"already-checked\n")
        self.dictionary.write_bytes(b"still-pending\n")
        self.plan.dictionaries = (str(first), str(self.dictionary))
        runner = NativeCpuRunner(self.plan)
        runner._progress = lambda payload: runner.request_stop() if payload["job_index"] == 2 else None
        self.assertTrue(runner.run()["cancelled"])
        verified = []
        original = verify_candidate
        def verify(password, records):
            verified.append(password)
            return original(password, records)
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify):
            self.assertTrue(NativeCpuRunner(self.plan).run()["exhausted"])
        self.assertEqual(verified, [b"still-pending"])

    def test_changed_target_does_not_use_old_cpu_offset(self):
        self.dictionary.write_bytes(b"incorrect\n")
        self.runner._progress = lambda p: self.runner.request_stop() if p["current"] else None
        self.assertTrue(self.runner.run()["cancelled"])
        self.hash.write_text(fixture(password=b"incorrect"), encoding="ascii")
        self.assertEqual(NativeCpuRunner(self.plan).run()["password"], "incorrect")

    def test_changed_partial_dictionary_restarts_and_running_change_never_completes(self):
        self.dictionary.write_bytes(b"incorrect\n" * 12)
        self.runner._progress = lambda p: self.runner.request_stop() if p["current"] else None
        self.assertTrue(self.runner.run()["cancelled"])
        self.assertFalse(list(self.plan.session_dir.glob("*.exhausted")))
        self.dictionary.write_bytes(b"password\n" + b"incorrect\n" * 12)
        self.assertEqual(NativeCpuRunner(self.plan).run()["password"], "password")
        self.dictionary.write_bytes(b"incorrect\n")
        def changed(password, records):
            self.dictionary.write_bytes(b"changed-in-flight\n")
            return verify_candidate(password, records)
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=changed):
            self.assertTrue(NativeCpuRunner(self.plan).run()["error"])
        self.assertFalse(list(self.plan.session_dir.glob("*.exhausted")))

    def test_failed_dictionary_never_gets_completed_record(self):
        self.dictionary.write_bytes(b"$HEX[invalid]\n")
        self.assertTrue(self.runner.run()["error"])
        self.assertFalse(list(self.plan.session_dir.glob("*.exhausted")))
        self.dictionary.write_bytes(b"password\n")
        self.assertTrue(NativeCpuRunner(self.plan).run()["cracked"])
        self.assertFalse(list(self.plan.session_dir.glob("*.exhausted")))

    def test_unsupported_and_malformed_records_fail_without_exhaustion(self):
        valid = fixture(version=2)
        cases = [fixture(version=2, pair=0x80), fixture(version=3), "garbage\n",
                 fixture() + fixture(version=2, pair=1),
                 fixture() + fixture().replace("49454545", "74657374")]
        fields = valid.strip().split("*")
        eapol = bytearray.fromhex(fields[7])
        eapol[81] = 1
        fields[7] = eapol.hex()
        cases.append("*".join(fields))
        for text in cases:
            with self.subTest(text=text[:12]):
                self.hash.write_text(text, encoding="ascii")
                result = NativeCpuRunner(self.plan).run()
                self.assertTrue(result["error"], result)
                self.assertFalse(result["exhausted"])
        self.hash.write_text(valid, encoding="ascii")
        for attr, value in (("mode", "2500"), ("mask", "?d")):
            with patch.object(self.plan, attr, value):
                self.assertTrue(NativeCpuRunner(self.plan).run()["error"])

    def test_raw_password_bytes_spaces_bom_and_hex(self):
        for password in (b" pass word ", b"\xffpassword", b"pass\tword", b"$HEX[70617373776f7264]"):
            self.hash.write_text(fixture(password), encoding="ascii")
            self.dictionary.write_bytes(b"\xef\xbb\xbf$HEX[" + password.hex().encode() + b"]\r\n")
            result = NativeCpuRunner(self.plan).run()
            self.assertTrue(result["cracked"], result)
            expected = " pass word " if password.startswith(b" ") else "$HEX[" + password.hex() + "]"
            self.assertEqual(result["password"], expected)
        for raw in (b"$HEX[zz]\n", b"\xff\xfepassword"):
            with self.assertRaises(ValueError):
                dictionary_candidate(raw, first=True)
        self.assertIsNone(dictionary_candidate(b"x" * 64))

    def test_corrupt_checkpoint_and_timeout_are_failures(self):
        self.dictionary.write_bytes(b"incorrect\n")
        self.runner._progress = lambda p: self.runner.request_stop() if p["current"] else None
        self.runner.run()
        checkpoint = next(self.plan.session_dir.glob("*.json"))
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        saved["offset"] = 1
        checkpoint.write_text(json.dumps(saved), encoding="utf-8")
        self.assertTrue(NativeCpuRunner(self.plan).run()["error"])
        runner = NativeCpuRunner(self.plan)
        runner.MAX_SECONDS = 0
        result = runner.run()
        self.assertTrue(result["error"])
        self.assertFalse(result["exhausted"])

    def test_benchmark_core_limit_and_cancellation(self):
        with patch("modules.crack_services.native_cpu_runner.os.cpu_count", return_value=4):
            self.assertEqual([worker_count(n) for n in (0, 1, 2, 64)], [4, 1, 2, 4])
        code, text = benchmark_cpu(2, Event(), seconds=0.05)
        self.assertEqual(code, 0)
        self.assertIn("2 workers", text)
        cancel = Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            benchmark_cpu(1, cancel)
        cancel.clear()
        def stop_after_candidate(password, records):
            cancel.set()
            return False
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=stop_after_candidate):
            with self.assertRaises(InterruptedError):
                benchmark_cpu(1, cancel, seconds=0.05)
        with patch("modules.crack_services.native_cpu_runner.hashlib.pbkdf2_hmac", return_value=bytes(32)):
            with self.assertRaises(RuntimeError):
                benchmark_cpu(1, Event())

    def test_pause_waits_for_committed_batch_resume_and_cancel_wakes(self):
        """真实条件变量等待，暂停中无新计算，继续和停止直接唤醒。"""
        self.plan.cpu_threads = 1
        self.dictionary.write_bytes(b"incorrect\n" * 100)
        paused, continued = Event(), Event()
        results, calls = [], []
        original = verify_candidate

        def verify(password, records):
            calls.append(password)
            if len(calls) == 4:
                self.runner.request_pause(True)
            return original(password, records)

        def progress(payload):
            self.progress.append(payload)
            if payload.get("paused") is True:
                paused.set()
            elif payload.get("paused") is False:
                continued.set()
                self.runner.request_pause(True)

        self.runner._progress = progress
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify):
            worker = Thread(target=lambda: results.append(self.runner.run()))
            worker.start()
            try:
                self.assertTrue(paused.wait(2))
                self.assertEqual(len(calls), 4)
                checkpoint = next(self.plan.session_dir.glob("cpu-*.json"))
                self.assertEqual(json.loads(checkpoint.read_text())["checked"], 4)
                self.runner.request_pause(False)
                self.assertTrue(continued.wait(2))
                self.runner.request_stop()
            finally:
                self.runner.request_stop()
                worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertTrue(results[0]["cancelled"])

    def test_candidate_sample_is_real_and_never_written_to_checkpoint(self):
        self.dictionary.write_bytes(b"unique-candidate-123\n")
        self.assertTrue(self.runner.run()["exhausted"])
        self.assertEqual(self.progress[-1]["guess"], "unique-candidate-123")
        self.assertNotIn("unique-candidate-123", " ".join(self.messages))
        for path in self.plan.session_dir.glob("*.json"):
            self.assertNotIn("unique-candidate-123", path.read_text(encoding="utf-8"))

    def test_archive_hit_records_full_member_and_reports_actual_cache(self):
        import zipfile
        archive = self.root / "words.zip"
        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("nested/a.txt", b"password\n")
            stream.writestr("other/b.txt", b"incorrect\n")
        self.plan.dictionaries = (str(archive),)
        result = self.runner.run()
        self.assertEqual(result["found_dictionary"], "words.zip / nested/a.txt")
        cache = next(Path(event["cache_directory"]) for event in self.progress if "cache_directory" in event)
        self.assertTrue((cache / "nested" / "a.txt").is_file())
        self.assertTrue((cache / "other" / "b.txt").is_file())


if __name__ == "__main__":
    unittest.main()
