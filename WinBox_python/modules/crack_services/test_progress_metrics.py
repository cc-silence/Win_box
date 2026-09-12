"""GPU 状态分片、活动时间及稳定显示契约回归；不用真实计算设备。"""

import gzip
import io
import tempfile
import unittest
import zipfile
from collections import deque
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from .crack_service import CrackService
from .dictionary_sources import _extract
from .hashcat_runner import HashcatRunner
from .models import CrackTarget
from .output_protocol import HashcatOutputProtocol
from .progress_metrics import normalize_eta, parse_speed
from .test_crack_queue import CrackQueueFixture, FakeProcess


GPU_STATUS = ("\x1b[32mStatus...........: Running\x1b[0m\r\n"
    "Speed.#1.........: 123.4 kH/s (78.90ms) @ Accel:64 Loops:1024 Thr:256 Vec:1\r\n"
    "Speed.#2.........: 234.5 kH/s (81.23ms) @ Accel:64 Loops:1024 Thr:256 Vec:1\r\n"
    "Speed.#*.........: 357.9 kH/s\r\n"
    "Progress.........: 4000000000/5000000000 (80.00%)\r\n"
    "Time.Estimated...: Fri Sep 11 15:30:00 2026 (1 hour, 2 mins)\r\n"
    "Candidates.#1....: synthetic-one -> synthetic-two\r\n"
    "Hardware.Mon.#1..: Temp: 65c Fan: 40% Util: 99% Core:1800MHz Mem:7000MHz Bus:16\r\n"
    "Hardware.Mon.#2..: Temp: 66c Fan: 41% Util: 98% Core:1810MHz Mem:7010MHz Bus:16\r\n\r\n")


class ProgressMetricsTests(unittest.TestCase):
    """控制单调时钟验证合并、单位及暂停显示契约。"""

    def setUp(self):
        self.clock = patch("modules.crack_services.crack_service.time.monotonic", return_value=100).start()
        self.addCleanup(patch.stopall)
        self.service = CrackService()
        self.service.snapshot = replace(self.service.snapshot, task_state="running", targets=(CrackTarget(hash_file="fake"),))
        self.service._on_target_started("fake")

    def send(self, seconds, **payload):
        self.clock.return_value = seconds
        self.service._on_progress(payload)
        return self.service.snapshot.progress

    def test_partial_status_retains_known_large_total_speed_eta_and_hardware(self):
        first = self.send(100, phase_id="one:compute", current=4_000_000_000, total=5_000_000_000,
                          speed="120.12 kH/s (10ms) @ Accel:64", eta="01:02:00", hw="#1", temperature="65.0°C")
        last = self.send(101, phase_id="one:compute", current=0, total=0, indeterminate=True,
                         speed="", eta="", hw="", title="different wording")
        self.assertEqual((last.current, last.total), (first.current, first.total))
        self.assertFalse(last.indeterminate)
        self.assertEqual((last.speed, last.eta, last.hw, last.temperature),
                         ("120.1 kH/s", "01:02:00", "#1", "65.0°C"))

    def test_speed_first_valid_and_sixty_second_event_boundary(self):
        self.send(100, phase_id="compute", title="waiting")
        self.assertEqual(self.send(103, speed="10 kH/s").speed, "10.0 kH/s")
        self.assertEqual(self.send(162.999, speed="20 kH/s").speed, "10.0 kH/s")
        self.assertEqual(self.send(163, speed="20 kH/s").speed, "20.0 kH/s")
        self.assertEqual(self.send(224, speed="").speed, "20.0 kH/s")
        self.assertEqual(self.send(225, speed="30 kH/s").speed, "30.0 kH/s")

    def test_zero_initialization_does_not_delay_first_measured_speed(self):
        self.assertEqual(self.send(100, phase_id="compute", speed="0 H/s").speed, "")
        self.assertEqual(self.send(101, speed="12.3 kH/s").speed, "12.3 kH/s")
        self.assertEqual(self.send(160.999, speed="0 H/s").speed, "12.3 kH/s")
        self.assertEqual(self.send(161, speed="0 H/s").speed, "0.0 H/s")

    def test_current_only_update_uses_known_total(self):
        self.send(100, phase_id="compute", current=100, total=1000)
        progress = self.send(110, current=300)
        self.assertEqual((progress.current, progress.total, progress.average_speed), (300, 1000, 20))
        progress = self.send(111, current=0, total=0)
        self.assertEqual((progress.current, progress.total), (300, 1000))

    def test_phase_not_title_and_byte_preparation_never_enters_hash_average(self):
        self.send(100, phase_id="cache", counter_unit="bytes", current=999, total=1000)
        progress = self.send(101, phase_id="compute", current=0, total=0, title="starting")
        self.assertTrue(progress.indeterminate)
        self.assertEqual(progress.total, 0)
        self.send(110, phase_id="compute", current=1000, total=10000, speed="100 H/s")
        progress = self.send(120, title="new title", current=2000, total=10000)
        self.assertEqual(progress.average_speed, 100)
        next_job = self.send(121, phase_id="other-member:compute", current=0, total=0)
        self.assertEqual(next_job.average_speed, 0)
        self.assertTrue(next_job.indeterminate)

    def test_pause_contract_retains_values_and_excludes_pause_from_average(self):
        self.service._worker = Mock(_options={"compute_mode": "gpu"})
        patch.object(HashcatRunner, "SUPPORTS_PAUSE", True).start()
        self.send(100, phase_id="compute", current=1000, total=10000, speed="100 H/s", eta="00:01:30")
        self.send(110, current=2000, total=10000)
        self.assertTrue(self.service.set_paused(True))
        self.assertEqual(self.service.snapshot.task_state, "running")
        self.send(110, paused=True, active_at=110)
        before = self.service.snapshot.progress
        paused = self.send(170, phase_id="late-fragment", current=0, total=10,
                           speed="0 H/s", eta="", hw="different device")
        self.assertEqual(paused, before)
        self.assertEqual((paused.speed, paused.average_speed, paused.eta), ("100.0 H/s", 100, "00:01:30"))
        self.assertTrue(self.service.set_paused(False))
        self.send(170, paused=False, active_at=170)
        progress = self.send(180, current=3000, total=10000)
        self.assertEqual(progress.average_speed, 100)
        self.assertEqual(self.service.snapshot.targets[0].elapsed_seconds, 20)
        self.service.stop_async()
        self.send(181, speed="999 H/s")
        self.assertEqual(self.service.snapshot.progress.speed, "100.0 H/s")
        self.service._on_target_done({"index": 0, "cancelled": True})
        self.assertEqual(self.service.snapshot.targets[0].progress.speed, "100.0 H/s")

    def test_cpu_byte_counter_keeps_candidate_units_and_explicit_average(self):
        self.send(100, phase_id="cpu", counter_unit="bytes", speed_unit="candidates/s", current=100, total=1000)
        progress = self.send(110, current=900, total=1000, speed="7.5 candidates/s", average_speed=6.25, eta="00:00:02")
        self.assertEqual(progress.average_speed, 6.25)
        self.assertEqual(progress.speed_unit, "candidates/s")
        self.assertEqual(self.send(120, title="partial").average_speed, 6.25)

    def test_fragmented_conpty_aggregate_fallback_and_normalized_fields(self):
        runner = HashcatRunner(None, self.service._on_progress)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = 0
        protocol = HashcatOutputProtocol(lambda line: runner._parse_status_line(line, "fixture"), lambda *_: None)
        raw = GPU_STATUS.encode()
        for byte in raw:
            protocol.feed(bytes([byte]))
        protocol.finish()
        progress = self.service.snapshot.progress
        self.assertEqual(progress.speed, "357.9 kH/s")
        self.assertEqual(progress.total, 5_000_000_000)
        self.assertEqual(progress.eta, "01:02:00")
        self.assertEqual(progress.hw, "")
        self.assertEqual(progress.temperature, "65.0°C / 66.0°C")
        self.assertEqual(progress.core_clock, "1800.0MHz / 1810.0MHz")
        self.clock.return_value = 160
        protocol.feed(b"Speed.#1.........: 222.2 kH/s (1ms) @ Thr:256\r\n\r\n")
        self.assertEqual(self.service.snapshot.progress.speed, "222.2 kH/s")
        self.assertEqual(self.service.snapshot.progress.total, 5_000_000_000)

    def test_invalid_aggregate_uses_valid_single_device_speed(self):
        runner = HashcatRunner(None, self.service._on_progress)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = 0
        protocol = HashcatOutputProtocol(lambda line: runner._parse_status_line(line, "fixture"), lambda *_: None)
        protocol.feed(b"Speed.#1.........: 12.3 MH/s (1ms) @ Thr:256\r\nSpeed.#*.........: N/A\r\n\r\n")
        self.assertEqual(self.service.snapshot.progress.speed, "12.3 MH/s")

    def test_late_fields_publish_without_blank_or_reusing_counter_samples(self):
        runner = HashcatRunner(None, self.service._on_progress)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = 0
        protocol = HashcatOutputProtocol(lambda line: runner._parse_status_line(line, "fixture"), lambda *_: None)
        protocol.feed(b"Speed.#1.........: 100 H/s\r\nProgress.........: 1000/10000\r\n")
        self.clock.return_value = 110
        protocol.feed(b"Progress.........: 2000/10000\r\n")
        self.assertEqual(self.service.snapshot.progress.average_speed, 100)
        self.clock.return_value = 120
        protocol.feed(b"Time.Estimated...: Fri Sep 11 2026 (80 secs)\r\n")
        self.assertEqual(self.service.snapshot.progress.eta, "00:01:20")
        self.assertEqual(self.service.snapshot.progress.average_speed, 100)
        protocol.feed(b"Hardware.Mon.#1..: Temp: 65c Util: 99%\r\n")
        self.assertEqual(self.service.snapshot.progress.temperature, "65.0°C")
        self.assertEqual(self.service.snapshot.progress.current, 2000)
        self.clock.return_value = 161
        protocol.feed(b"Candidates.#1....: synthetic-one -> synthetic-two\r\n")
        self.assertEqual(self.service._speed_updated_at, 100)
        protocol.feed(b"Speed.#1.........: 200 H/s\r\nProgress.........: 3000/10000\r\n")
        self.assertEqual(self.service.snapshot.progress.speed, "200.0 H/s")

    def test_eta_and_speed_units(self):
        self.assertEqual(normalize_eta("Fri Sep 11 2026 (2 days, 3 hours, 4 mins, 5 secs)"), "2天 03:04:05")
        self.assertEqual(normalize_eta("Next Big Bang"), "")
        self.assertEqual(parse_speed("2.5 MH/s (1ms) @ Thr:256"), (2500000, "H/s"))
        self.assertIsNone(parse_speed("unknown"))
        self.assertIsNone(parse_speed("... H/s"))

    def test_gpu_pause_keys_need_status_ack_and_failed_write_does_not_pause(self):
        events = []
        runner = HashcatRunner(None, events.append)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = 0
        runner._process = FakeProcess(hold=True)
        self.assertTrue(runner.request_pause(True))
        self.assertEqual(runner._process.stdin.getvalue(), b"p")
        self.assertFalse(runner._pause_event.is_set())
        self.assertFalse(runner.request_pause(True))
        runner._parse_status_line("Status...........: Paused", "test")
        self.assertTrue(runner._pause_event.is_set())
        self.assertTrue(events[-1]["paused"])
        self.assertTrue(runner.request_pause(False))
        self.assertEqual(runner._process.stdin.getvalue(), b"pr")
        self.assertTrue(runner._pause_event.is_set())
        runner._parse_status_line("Status...........: Running", "test")
        self.assertFalse(runner._pause_event.is_set())
        runner._process.stdin.close()
        self.assertFalse(runner.request_pause(True))
        runner._process.kill()
        runner._process.stdout.close()

    def test_selected_gpu_name_capacity_and_clock_are_distinct(self):
        from .device_probe import _parse_devices
        from .hashcat_runner import HashcatPlan
        devices = _parse_devices("OpenCL Info:\nBackend Device ID #2\nType.....: GPU\nName.....: Synthetic GPU\nMemory.Total.....: 8192 MB\n")
        runner = HashcatRunner(HashcatPlan(device_ids=("2",), devices=devices), self.service._on_progress)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = 0
        runner._parse_status_line("Hardware.Mon.#2..: Temp:65c Util:99% Core:1800MHz Mem:7000MHz", "test")
        progress = self.service.snapshot.progress
        self.assertEqual((progress.hw, progress.memory_capacity, progress.core_clock), ("Synthetic GPU", "8 GB", "1800.0MHz"))
        self.assertNotEqual(progress.memory_capacity, progress.memory_clock)

    def test_common_chinese_benchmark_keeps_original_units_parseable(self):
        from .progress_metrics import benchmark_summary
        self.assertEqual(benchmark_summary("Speed.#1: Native CPU / OpenSSL (2 workers): 120.5 candidates/s"), "每秒 120.5 个密码")
        self.assertEqual(benchmark_summary("Speed.#1.........: 12.3 kH/s (1ms) @ Thr:256"), "每秒 12,300 个密码")

    def test_archive_known_selected_totals_only(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            archive = root / "dictionary.zip"
            with zipfile.ZipFile(archive, "w") as stream:
                stream.writestr("a.txt", b"password\n" * 10)
                stream.writestr("ignored.bin", b"x" * 500)
            events = []
            _extract(archive, root / "cache", Event(), events.append)
            self.assertEqual((events[-1]["current"], events[-1]["total"]), (90, 90))
            self.assertFalse(events[-1]["indeterminate"])
            archive = root / "dictionary.gz"
            with gzip.open(archive, "wb") as stream:
                stream.write(b"password\n")
            events.clear()
            _extract(archive, root / "cache", Event(), events.append)
            self.assertTrue(all(event["indeterminate"] for event in events))


class GpuProgressQueueTests(CrackQueueFixture):
    """真实 worker/fake GPU 从缓存准备到终局保存的整体链路。"""

    def test_cache_full_and_partial_status_reaches_saved_terminal_progress(self):
        class Fragments(io.BytesIO):
            def read1(self, size):
                return super().read1(7)
        def output():
            process = FakeProcess()
            process.stdout = Fragments(("Dictionary cache building fixture.txt: 500 bytes (50.00%)\r\n"
                + GPU_STATUS + "Status...........: Exhausted\r\n\r\n").encode())
            return process
        self.factory = output
        observed = []
        self.service.snapshotChanged.connect(lambda snapshot: observed.append(snapshot.progress))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        cache = [p for p in observed if ":prepare:" in p.phase_id and p.total]
        self.assertTrue(cache)
        self.assertEqual((cache[0].current, cache[0].total), (5000, 10000))
        last = self.service.snapshot.targets[0].progress
        self.assertEqual((last.current, last.total), (4_000_000_000, 5_000_000_000))
        self.assertEqual((last.speed, last.eta), ("357.9 kH/s", "01:02:00"))
