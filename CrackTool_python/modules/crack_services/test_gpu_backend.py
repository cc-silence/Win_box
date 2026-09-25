"""显式后端与真实异步队列验收；仅合成文件和模拟进程，不使用真实 GPU。"""

import io
import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock, patch

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .device_probe import _parse_devices, probe_hashcat
from .gpu_backend import GpuBackendPolicy, backend_arguments, benchmark_gpu, cuda_initialization_error, cuda_failure_exit, physical_device_key
from .hashcat_runner import HashcatRunner
from .test_crack_queue import CrackQueueFixture, FakeProcess


def device_text(backend="OpenCL", number="2", pci="01:00.0", name="NVIDIA Test"):
    """构造带真实字段名称的 7.1.2 枚举样本；编号与 PCI 身份独立。"""
    return (f"{backend} Info:\nBackend Device ID #{number}\nType...........: GPU\n"
            f"Name...........: {name}\nPCI.Addr.BDF...: {pci}\nMemory.Total...: 8192 MB\n")


CUDA_FAILURE = "Failed to initialize NVIDIA RTC library.\nCUDA Toolkit not installed.\n"
IDENTITY = "0000:01:00.0|nvidia"


class BackendPolicyTests(unittest.TestCase):
    """验证默认参数、初始化签名白名单和跨后端编号映射。"""

    def test_flags_and_normalization(self):
        self.assertIn("--backend-ignore-cuda", backend_arguments())
        self.assertIn("--backend-ignore-hip", backend_arguments())
        self.assertNotIn("--backend-ignore-metal", backend_arguments())
        self.assertNotIn("--backend-ignore-metal", backend_arguments(True))
        self.assertEqual(backend_arguments()[:2], ["-D", "2"])
        self.assertIn("--backend-ignore-opencl", backend_arguments(True))
        self.assertNotIn("--backend-ignore-cuda", backend_arguments(True))
        self.assertEqual(backend_arguments(True, cpu_only=True)[:2], ["-D", "1"])
        self.assertIn("--backend-ignore-cuda", backend_arguments(True, cpu_only=True))
        for value in (None, False, "false", "0"):
            self.assertFalse(CaptureSettingsManager.normalize_gpu_settings({"use_cuda": value})["use_cuda"])
        self.assertTrue(CaptureSettingsManager.normalize_gpu_settings({"use_cuda": "true"})["use_cuda"])
        self.assertEqual(CaptureSettingsManager.normalize_gpu_settings({"gpu_device": "2"})["gpu_device"], "")
        with self.assertRaises(ValueError):
            backend_arguments(device_ids=("1,--force",))

    def test_parse_aliases_and_physical_identity(self):
        devices = _parse_devices(device_text("CUDA", "1") + device_text())
        self.assertEqual(len(devices), 2)
        self.assertEqual([physical_device_key(d) for d in devices], [IDENTITY, IDENTITY])
        self.assertEqual(devices[1].memory_mb, 8192)
        self.assertEqual(physical_device_key(replace(devices[0], pci_address="")), "")
        self.assertNotEqual(physical_device_key(replace(devices[0], pci_address="02:00.0")), IDENTITY)

    def test_known_signatures_not_generic_cuda(self):
        for text in (CUDA_FAILURE, "cuInit(): CUDA_ERROR_NO_DEVICE", "CUDA_ERROR_INSUFFICIENT_DRIVER",
                     "cuInit(): no CUDA-capable device is detected", "Failed to initialize CUDA library."):
            self.assertTrue(cuda_initialization_error(text), text)
        for text in ("CUDA Toolkit recommended", "CUDA API 13.2", "Status: Exhausted", "CUDA_ERROR_OUT_OF_MEMORY",
                     "CUDA_ERROR_ILLEGAL_ADDRESS", CUDA_FAILURE + "Permission denied", CUDA_FAILURE + "out of memory"):
            self.assertFalse(cuda_initialization_error(text), text)

    def test_default_probe_filters_duplicate_backend_and_cpu(self):
        text = device_text("CUDA", "1") + device_text() + device_text("OpenCL", "3", name="Intel CPU").replace("GPU", "CPU")
        policy = GpuBackendPolicy()
        with patch("modules.crack_services.device_probe._run_capture", return_value=(0, text)) as capture:
            self.assertEqual([d.device_id for d in policy.prepare("fake.exe", Event(), Mock())], ["2"])
        self.assertIn("--backend-ignore-cuda", capture.call_args.args[1])
        self.assertEqual(policy.device_ids, ("2",))

    def test_fallback_maps_pci_not_number_or_name(self):
        policy = GpuBackendPolicy(True, IDENTITY)
        other = device_text("OpenCL", "1", "02:00.0")
        with patch("modules.crack_services.device_probe._run_capture", side_effect=[
                (0, device_text("CUDA", "1")), (0, other + device_text("OpenCL", "7"))]):
            policy.prepare("fake.exe", Event(), Mock())
            policy.fallback("fake.exe", Event(), Mock(), CUDA_FAILURE)
        self.assertEqual(policy.device_ids, ("7",))
        self.assertTrue(policy.fell_back)
        with self.assertRaises(RuntimeError):
            policy.fallback("fake.exe", Event(), Mock(), CUDA_FAILURE)

    def test_missing_or_ambiguous_physical_card_fails_closed(self):
        for text in (device_text(pci="02:00.0"), device_text() + device_text(number="4")):
            policy = GpuBackendPolicy(True, IDENTITY)
            with patch("modules.crack_services.device_probe._run_capture", return_value=(0, text)):
                with self.assertRaisesRegex(RuntimeError, "OpenCL"):
                    policy.fallback("fake.exe", Event(), Mock(), CUDA_FAILURE)
            self.assertTrue(policy.fell_back)

    def test_no_cuda_device_and_amd_explicit_fallback(self):
        for identity in ("", "0000:01:00.0|amd"):
            policy = GpuBackendPolicy(True, identity)
            outputs = [(0, device_text(name="AMD Radeon"))]
            if not identity:
                outputs.insert(0, (-1, "No CUDA compatible platform found."))
            with patch("modules.crack_services.device_probe._run_capture", side_effect=outputs):
                policy.prepare("fake.exe", Event(), Mock())
            self.assertFalse(policy.use_cuda)
            self.assertTrue(policy.fell_back)

    def test_cancel_notification_suppresses_reprobe(self):
        event = Event()
        policy = GpuBackendPolicy(True)
        with patch("modules.crack_services.device_probe._run_capture") as capture:
            with self.assertRaises(InterruptedError):
                policy.fallback("fake.exe", event, lambda *_: event.set(), CUDA_FAILURE)
        capture.assert_not_called()

    def test_benchmark_uses_selection_and_one_fallback(self):
        settings = {"use_cuda": True, "gpu_device": "1", "gpu_backend": "cuda", "gpu_identity": IDENTITY, "workload": 1}
        with patch("modules.crack_services.device_probe._run_capture", side_effect=[
                (0, device_text("CUDA", "1")), (-1, CUDA_FAILURE), (0, device_text(number="7")),
                (0, "Speed.#7: 1 kH/s")]) as capture:
            code, text = benchmark_gpu("fake.exe", settings, Event())
        self.assertEqual(code, 0)
        self.assertIn(CUDA_FAILURE.strip(), text)
        self.assertIn("--backend-ignore-opencl", capture.call_args_list[1].args[1])
        self.assertEqual(capture.call_args_list[3].args[1][-2:], ["-d", "7"])
        self.assertTrue(settings["use_cuda"])

    def test_abort_and_other_nonerror_exit_codes_do_not_fallback(self):
        for code in range(7):
            self.assertFalse(cuda_failure_exit(code))
        for code in (-1, -1073741819, 255, 4294967295, 3221225477):
            self.assertTrue(cuda_failure_exit(code))

    def test_platform_vendor_binds_amd_without_vendor_in_device_name(self):
        text = "OpenCL Platform ID #1\nVendor.........: Advanced Micro Devices, Inc.\n"
        text += device_text(name="gfx1100").split("OpenCL Info:\n", 1)[1]
        self.assertEqual(physical_device_key(_parse_devices(text)[0]), "0000:01:00.0|amd")

    def test_probe_fallback_diagnostics_and_version_remain_visible(self):
        with patch("modules.crack_services.device_probe.Path.is_file", return_value=True), \
                patch("modules.crack_services.device_probe.probe_windows_compute_host"), \
                patch("modules.crack_services.device_probe.host_detection_notes", return_value=()), \
                patch("modules.crack_services.device_probe._run_capture", side_effect=[
                    (0, "v7.1.2"), (-1, CUDA_FAILURE), (0, device_text())]) as capture:
            version, devices, notes = probe_hashcat("fake.exe", settings={"use_cuda": True})
        self.assertEqual(version, "7.1.2")
        self.assertEqual(devices[0].backend, "OpenCL")
        self.assertIn(CUDA_FAILURE.strip(), "\n".join(notes))
        self.assertEqual(capture.call_count, 3)

    def test_enumerated_cuda_with_failed_rtc_is_not_usable(self):
        policy = GpuBackendPolicy(True)
        with patch("modules.crack_services.device_probe._run_capture", side_effect=[
                (0, CUDA_FAILURE + device_text("CUDA", "1")), (0, device_text())]):
            policy.prepare("fake.exe", Event(), Mock())
        self.assertTrue(policy.fell_back)
        self.assertEqual(policy.devices[0].backend, "OpenCL")

    def test_benchmark_second_failure_preserves_first_and_stops(self):
        with patch("modules.crack_services.device_probe._run_capture", side_effect=[
                (0, device_text("CUDA", "1")), (-1, CUDA_FAILURE), (0, device_text()),
                (-1, "OpenCL build failed")]) as capture:
            code, text = benchmark_gpu("fake.exe", {"use_cuda": True}, Event())
        self.assertEqual(code, -1)
        self.assertEqual(capture.call_count, 4)
        self.assertIn(CUDA_FAILURE.strip(), text)
        self.assertIn("OpenCL build failed", text)

    def test_benchmark_cancel_after_cuda_failure_never_reprobes(self):
        cancel = Event()
        def capture(exe, args, event, **kwargs):
            if "-b" in args:
                cancel.set()
                return -1, CUDA_FAILURE
            return 0, device_text("CUDA", "1")
        with patch("modules.crack_services.device_probe._run_capture", side_effect=capture) as mocked:
            benchmark_gpu("fake.exe", {"use_cuda": True}, cancel)
        self.assertEqual(mocked.call_count, 2)


class BackendQueueTests(CrackQueueFixture):
    """从真实服务启动至结束，模拟输出泵、结果查询及每次重探编号。"""

    def setUp(self):
        super().setUp()
        self.options.update(use_cuda=True, gpu_device="1", gpu_backend="cuda", gpu_identity=IDENTITY,
                            after_action="none")
        self.messages = []
        self.service.messageGenerated.connect(lambda text, level: self.messages.append(text))
        self.probes = []
        def capture(exe, args, cancel=None, **kwargs):
            self.probes.append(args)
            return 0, device_text("CUDA", "1") if "--backend-ignore-opencl" in args else device_text(number="7")
        patch("modules.crack_services.device_probe._run_capture", side_effect=capture).start()
        patch("modules.crack_services.dictionary_availability.preflight_sources", return_value={
            "paths": (str(self.root / "dict.txt"),), "roots": {str(self.root / "dict.txt"): (str(self.root / "dict.txt"),)},
            "failures": {}}).start()
        self.log_paths = []
        def save(diagnostic):
            path = self.root / f"diagnostic-{len(self.log_paths)}.log"
            path.write_bytes(b"".join(diagnostic.lines))
            self.log_paths.append(path)
            return str(path)
        patch("modules.crack_services.hashcat_runner.FailureDiagnostic.save", save).start()

    def failure_then(self, second=1, text="Status: Exhausted\nProgress: 1/1\n"):
        """首个进程失败，随后给定退出码；所有句柄仍走真实执行器收尾。"""
        def factory():
            first = len(self.processes) == 0
            process = FakeProcess(code=-1 if first else second)
            process.stdout = io.BytesIO((CUDA_FAILURE if first else text).encode())
            return process
        self.factory = factory

    def test_same_card_once_and_next_target_effective_opencl(self):
        self.two_targets()
        self.failure_then()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 3)
        self.assertEqual([a[a.index("-d") + 1] for a in self.args], ["1", "7", "7"])
        self.assertIn("--backend-ignore-opencl", self.args[0])
        self.assertTrue(all("--backend-ignore-cuda" in a for a in self.args[1:]))
        self.assertTrue(all(t.status == "exhausted" for t in self.service.snapshot.targets))
        self.assertTrue(self.service._last_options["use_cuda"])
        self.assertIn(CUDA_FAILURE.strip(), self.log_paths[0].read_text(encoding="utf-8"))
        self.assertTrue(any("本次后续目标" in text for text in self.messages))

    def test_fallback_failure_uses_shared_retry_then_next_target_probe(self):
        self.two_targets()
        self.failure_then(-1, "OpenCL build failed\n")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 6)
        self.assertIn("--backend-ignore-opencl", self.args[0])
        self.assertTrue(all("--backend-ignore-cuda" in args for args in self.args[1:]))
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["failed", "failed"])
        self.assertIn("NVIDIA RTC", self.log_paths[0].read_text(encoding="utf-8"))
        self.assertIn("OpenCL build failed", self.service.snapshot.last_error)
        self.assertGreaterEqual(len(self.log_paths), 2)

    def test_success_warning_does_not_fallback(self):
        process = FakeProcess(code=1)
        process.stdout = io.BytesIO((CUDA_FAILURE + "Status: Exhausted\nProgress: 1/1\n").encode())
        self.factory = lambda: process
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertIn("--backend-ignore-opencl", self.args[0])

    def test_general_failure_does_not_switch_backend(self):
        def factory():
            process = FakeProcess(code=-1)
            process.stdout = io.BytesIO(b"CUDA_ERROR_OUT_OF_MEMORY\n")
            return process
        self.factory = factory
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertTrue(self.args)
        self.assertTrue(all("--backend-ignore-opencl" in a for a in self.args))

    def test_cancel_between_attempts_prevents_opencl_process(self):
        self.failure_then()
        original = GpuBackendPolicy.fallback
        def fallback(policy, exe, cancel, message, reason):
            return original(policy, exe, cancel, lambda *args: (message(*args), cancel.set()), reason)
        with patch.object(GpuBackendPolicy, "fallback", fallback):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertNotEqual(self.service.snapshot.targets[0].status, "failed")

    def test_restore_is_backend_bound_and_completed_dictionary_survives(self):
        self.failure_then()
        original_spawn = self.spawn
        def spawn(args, **kwargs):
            restore = self.root / "unused"
            if "--restore-file-path" in args:
                from pathlib import Path
                restore = Path(args[args.index("--restore-file-path") + 1])
                if "--backend-ignore-opencl" in args:
                    restore.write_bytes(b"CUDA checkpoint")
            return original_spawn(args, **kwargs)
        self.popen.side_effect = spawn
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2)
        self.assertNotEqual(self.args[0][self.args[0].index("--restore-file-path") + 1],
                            self.args[1][self.args[1].index("--restore-file-path") + 1])
        self.assertNotIn("--restore", self.args[1])
        previous = len(self.args)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), previous)

    def test_default_queue_never_uses_cuda(self):
        self.options.pop("use_cuda")
        self.options.update(gpu_backend="opencl", gpu_device="2")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertIn("--backend-ignore-cuda", self.args[0])
        self.assertEqual(self.args[0][self.args[0].index("-d") + 1], "7")

    def test_cpu_route_retains_cuda_preference_without_gpu_probe(self):
        self.options["compute_mode"] = "cpu"
        from .native_cpu_runner import NativeCpuRunner
        with patch.object(NativeCpuRunner, "run", return_value={"exhausted": True}) as run:
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        run.assert_called_once()
        self.assertEqual(self.probes, [])
        self.assertEqual(self.args, [])
        self.assertTrue(self.service._last_options["use_cuda"])

    def test_background_probe_freezes_preference_and_publishes_policy_snapshot(self):
        settings = dict(self.options)
        with patch("modules.crack_services.device_probe.probe_windows_compute_host"), \
                patch("modules.crack_services.device_probe.host_detection_notes", return_value=()), \
                patch("modules.crack_services.device_probe._run_capture", side_effect=[
                    (0, "v7.1.2"), (-1, CUDA_FAILURE), (0, device_text())]):
            self.assertTrue(self.service.probe_devices_async(settings["hashcat_path"], settings))
            settings["use_cuda"] = False
            self.finish()
        self.assertTrue(self.service.snapshot.gpu_requested_cuda)
        self.assertEqual(self.service.snapshot.devices[0].backend, "OpenCL")

    def test_early_memory_error_remains_disqualifying_after_log_truncation(self):
        def factory():
            process = FakeProcess(code=-1)
            process.stdout = io.BytesIO(("CUDA_ERROR_OUT_OF_MEMORY\n" + "padding\n" * 210 + CUDA_FAILURE).encode())
            return process
        self.factory = factory
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertTrue(all("--backend-ignore-opencl" in a for a in self.args))

    def test_cleanup_error_stops_without_fallback_or_extra_slot(self):
        self.failure_then()
        original = HashcatRunner._cleanup_process
        def cleanup(runner):
            original(runner)
            raise OSError("synthetic cleanup failure")
        with patch.object(HashcatRunner, "_cleanup_process", cleanup):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertIn("cleanup failure", self.service.snapshot.last_error)

    def test_previous_cracked_target_is_not_reset_or_published_twice(self):
        import subprocess
        self.two_targets()
        first = self.service.snapshot.targets[0]
        def factory():
            index = len(self.processes)
            process = FakeProcess(code=(0, -1, 1)[index])
            process.stdout = io.BytesIO((CUDA_FAILURE if index == 1 else "Status: Exhausted\nProgress: 1/1\n").encode())
            return process
        self.factory = factory
        self.query.side_effect = [subprocess.CompletedProcess([], 0, b"70617373776f7264"),
                                  subprocess.CompletedProcess([], 0, b"")]
        self.service._write_password_file = Mock(return_value=str(self.root / "result.txt"))
        found = []
        self.service.passwordFound.connect(lambda *args: found.append(args))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 3)
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["cracked", "exhausted"])
        self.assertEqual(len(found), 1)
        self.assertEqual(self.service._final_passwords[first.target_id], "password")


if __name__ == "__main__":
    unittest.main()
