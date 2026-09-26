"""Synthetic, isolated GPU batching regression tests; no GPU required."""

import hashlib
import hmac
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from .test_crack_queue import CrackQueueFixture
from .gpu_batch_results import BatchSession, parse_results, receipt_for
from .gpu_backend import GpuBackendPolicy
from .crack_service import _CrackQueueWorker
from .dictionary_completion import DictionaryCompletion
from .dictionary_availability import path_key
from modules.config_services.capture_settings_manager import CaptureSettingsManager


def record(number=1, ssid=b"fixture"):
    return f"WPA*01*{number:032x}*021122334455*0266778899aa*{ssid.hex()}***\n"


def result(number=1, ssid=b"fixture", password=b"password"):
    shown = ssid if all(32 <= value < 127 and value != 58 for value in ssid) else b"$HEX[" + ssid.hex().encode() + b"]"
    return f"{number:032x}:021122334455:0266778899aa:".encode() + shown + b"\t" + password.hex().encode() + b"\n"


class GpuBatchFixture(CrackQueueFixture):
    def setUp(self):
        super().setUp()
        patch.object(GpuBackendPolicy, "prepare", return_value=None).start()
        patch.object(GpuBackendPolicy, "bind", return_value=None).start()
        self.batch_query = patch("modules.crack_services.gpu_batch_results.capture_process",
                                 return_value=subprocess.CompletedProcess([], 0, b"")).start()
        self.two_targets()
        for number, target in enumerate(self.service.snapshot.targets, 1):
            Path(target.hash_file).write_text(record(number), encoding="ascii")
        self.options.update(gpu_dictionary_batch=True, try_ssid_password=False,
                            auto_open_dir=False, notify_on_cracked=False, after_action="none",
                            output_dir=str(self.root / "output"))
        self.messages = []
        self.service.messageGenerated.connect(lambda text, level: self.messages.append((text, level)))


class GpuBatchTests(GpuBatchFixture):
    def test_one_launch_per_dictionary_and_per_target_markers(self):
        second = self.root / "second.txt"
        second.write_bytes(b"wrongpassword\n")
        self.options["dictionaries"].append({"path": str(second), "enabled": True})
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2, self.messages)
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["exhausted"] * 2, self.messages)
        self.assertTrue(all("gpu-batch" in args[args.index("-m") + 2] for args in self.args))
        self.assertEqual(self.service.snapshot.batch_target_ids, ())

    def test_disabled_keeps_original_target_order(self):
        self.options["gpu_dictionary_batch"] = False
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2)
        self.batch_query.assert_not_called()

    def enable_names(self):
        self.options["try_ssid_password"] = True
        self.service.snapshot = replace(self.service.snapshot, targets=tuple(
            replace(t, ssid=f"NameTest{i}", ssid_hex=f"NameTest{i}".encode().hex())
            for i, t in enumerate(self.service.snapshot.targets)))

    def cancel_at_source(self, name):
        from .hashcat_runner import HashcatRunner
        original = HashcatRunner._drain
        def drain(runner, title, job_text=""):
            if Path(runner.plan.dictionaries[0]).name == name:
                self.service._worker._cancel.set()
                runner.request_stop()
                return ""
            return original(runner, title, job_text)
        with patch.object(HashcatRunner, "_drain", drain):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()

    def test_all_table_names_share_one_batch_and_queue_counts(self):
        self.enable_names()
        targets = self.service.snapshot.targets
        extra = replace(targets[0], target_id="unselected", hash_file="not-run", selected=False,
                        ssid="OtherName", ssid_hex=b"OtherName".hex())
        duplicate = replace(extra, target_id="duplicate", ssid="NameTest0", ssid_hex=b"NameTest0".hex())
        self.service.snapshot = replace(self.service.snapshot, targets=(*targets, extra, duplicate))
        second = self.root / "second.txt"
        second.write_bytes(b"wrongpassword\n")
        self.options["dictionaries"].append({"path": str(second), "enabled": True})
        inputs, counts = [], []
        original = self.spawn
        def spawn(args, **kwargs):
            inputs.append((Path(args[-1]).name, Path(args[-1]).read_bytes(),
                           Path(args[args.index("-m") + 2]).read_text(encoding="ascii")))
            return original(args, **kwargs)
        self.popen.side_effect = spawn
        self.service.snapshotChanged.connect(lambda s: counts.append((s.progress.job_index, s.progress.job_total))
                                             if s.batch_target_ids else None)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([row[0] for row in inputs], ["signal-names.txt", "dict.txt", "second.txt"], self.messages)
        self.assertEqual(inputs[0][1], b"".join(b"$HEX[" + name.hex().encode() + b"]\n"
                         for name in (b"NameTest0", b"NameTest1", b"OtherName")))
        self.assertEqual(len(inputs[0][2].splitlines()), 2)
        self.assertTrue({(1, 3), (2, 3), (3, 3)}.issubset(set(counts)), counts)
        self.assertTrue(all(total == 3 for _, total in counts), counts)
        self.assertEqual([t.status for t in self.service.snapshot.targets],
                         ["exhausted", "exhausted", "pending", "pending"])

    def test_finished_names_survive_cancel_and_restart(self):
        self.enable_names()
        self.cancel_at_source("dict.txt")
        self.assertEqual(len(list(self.root.glob("session-*/gpu-name-completion.json"))), 2, self.messages)
        self.assertEqual([Path(args[-1]).name for args in self.args], ["signal-names.txt", "dict.txt"])
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([Path(args[-1]).name for args in self.args], ["signal-names.txt", "dict.txt", "dict.txt"], self.messages)
        self.assertTrue(any("已完整跑过的名称字典" in text for text, _ in self.messages))

    def test_cancelled_names_are_not_committed_and_run_again(self):
        self.enable_names()
        self.cancel_at_source("signal-names.txt")
        self.assertFalse(list(self.root.glob("session-*/gpu-name-completion*.json")))
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([Path(args[-1]).name for args in self.args], ["signal-names.txt", "signal-names.txt", "dict.txt"], self.messages)

    def test_changed_name_set_runs_again_with_bounded_receipts(self):
        self.enable_names()
        self.cancel_at_source("dict.txt")
        targets = self.service.snapshot.targets
        self.service.snapshot = replace(self.service.snapshot, targets=(
            replace(targets[0], ssid="ChangedName", ssid_hex=b"ChangedName".hex()), targets[1]))
        self.cancel_at_source("dict.txt")
        self.assertEqual([Path(args[-1]).name for args in self.args],
                         ["signal-names.txt", "dict.txt", "signal-names.txt", "dict.txt"], self.messages)
        self.assertEqual(len(list(self.root.glob("session-*/gpu-name-completion.json"))), 2)
        self.assertFalse((self.root / "gpu-batch" / "signal-names.txt").exists())

    def test_name_receipt_binds_inputs_and_attempt_and_recovers_backup(self):
        from .gpu_batch_results import NameBatchCompletion
        session, plans = self.make_session()
        names = (b"NameTest0", b"NameTest1")
        proof = NameBatchCompletion(plans[0], names, lambda *args: None)
        self.assertFalse(proof.exists())
        proof.commit()
        self.assertTrue(NameBatchCompletion(plans[0], names, lambda *args: None).exists())
        proof.store.recovery_path.write_bytes(proof.store.path.read_bytes())
        proof.store.path.write_bytes(b"truncated{")
        recovered = NameBatchCompletion(plans[0], names, lambda *args: None)
        self.assertTrue(recovered.exists())
        self.assertTrue(recovered.store.warning)
        self.assertFalse(NameBatchCompletion(plans[0], (*names, b"AnotherName"), lambda *args: None).exists())
        self.assertFalse(NameBatchCompletion(replace(plans[0], session_name="new-attempt"), names, lambda *args: None).exists())
        Path(plans[0].hash_file).write_text(record(3), encoding="ascii")
        self.assertFalse(NameBatchCompletion(plans[0], names, lambda *args: None).exists())

    def test_names_only_can_use_unselected_name_for_short_selected_signal(self):
        self.options.update(try_ssid_password=True, dictionaries=[], dictionary_presets=[], selected_dictionary_presets=[])
        targets = self.service.snapshot.targets
        self.service.snapshot = replace(self.service.snapshot, targets=(
            replace(targets[0], ssid="short", ssid_hex=b"short".hex()),
            replace(targets[1], ssid="UsableName", ssid_hex=b"UsableName".hex(), selected=False)))
        self.assertTrue(self.service.start_async(self.options), self.messages)
        self.finish()
        self.assertEqual(len(self.args), 1, self.messages)
        self.assertEqual(Path(self.args[0][-1]).name, "signal-names.txt")
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["exhausted", "pending"])

    def test_name_hit_keeps_origin_and_survivor_continues(self):
        self.enable_names()
        self.batch_query.side_effect = lambda args, *a, **kw: subprocess.CompletedProcess(args, 0,
            result(1) if (self.root / "gpu-batch" / "signal-names.txt").exists() else b"")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["cracked", "exhausted"], self.messages)
        self.assertEqual(self.service.snapshot.targets[0].found_dictionary, "信号名称（批量）")
        self.assertEqual(len(self.args), 2)

    def test_partial_hit_routes_and_survivor_continues(self):
        second = self.root / "second.txt"
        second.write_bytes(b"wrongpassword\n")
        self.options["dictionaries"].append({"path": str(second), "enabled": True})
        def query(args, *unused, **kwargs):
            hashes = Path(args[-1]).read_text(encoding="ascii")
            return subprocess.CompletedProcess(args, 0, result(1) if f"{1:032x}" in hashes else b"")
        self.batch_query.side_effect = query
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["cracked", "exhausted"], self.messages)
        self.assertEqual(len(self.args), 2)
        self.assertEqual(self.service.snapshot.targets[0].found_dictionary, "dict.txt")

    def test_cancel_never_commits_unfinished_members(self):
        from .hashcat_runner import HashcatRunner
        def stop(runner, title, job_text=""):
            self.service._worker._cancel.set()
            runner.request_stop()
            return ""
        with patch.object(HashcatRunner, "_drain", stop):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertTrue(all(t.status in {"pending", "interrupted"} for t in self.service.snapshot.targets), self.messages)
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))

    def test_receipt_replayed_with_batch_disabled(self):
        target = self.service.snapshot.targets[0]
        worker = _CrackQueueWorker(self.service, str(self.root / "fake.exe"), [0], (), "", self.options)
        plan = worker._build_plan(target, 0)
        session = BatchSession(self.root, plan.exe, lambda *args: None)
        session.prepare([(target, plan)], str(self.root / "dict.txt"))
        (session.folder / "results.txt").write_bytes(result(1))
        session.collect_output()
        self.assertTrue(receipt_for(plan, target.target_id)["cracked"])
        self.options["gpu_dictionary_batch"] = False
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["cracked", "exhausted"], self.messages)
        self.assertEqual(len(self.args), 1)
        worker.rest_schedule.close()
        worker.deleteLater()

    def test_parse_non_ascii_colon_and_multiple_targets(self):
        members = [{"target_id": "one", "records": [record(1, b"a:b\xff").strip()]},
                   {"target_id": "two", "records": [record(2, b"plain").strip()]}]
        parsed = parse_results(result(2, b"plain") + result(1, b"a:b\xff", b"eight\xffxx"), members)
        self.assertEqual(parsed, {"one": b"eight\xffxx", "two": b"password"})
        with self.assertRaises(ValueError):
            parse_results(result(3), members)

    def test_setting_defaults_and_round_trip(self):
        manager = CaptureSettingsManager(self.root / "preferences.json")
        default = manager.normalize({})["crack"]
        self.assertTrue(default["gpu_dictionary_batch"])
        self.assertEqual(default["workload"], 3)
        manager.save({"crack": {"gpu_dictionary_batch": True}})
        self.assertTrue(manager.load()["crack"]["gpu_dictionary_batch"])
        manager.save({"crack": {"gpu_dictionary_batch": False}})
        self.assertFalse(manager.load()["crack"]["gpu_dictionary_batch"])
        self.assertFalse(manager.normalize({"crack": {"gpu_dictionary_batch": "false"}})["crack"]["gpu_dictionary_batch"])

    def test_missing_setting_starts_in_batch_mode(self):
        self.options.pop("gpu_dictionary_batch")
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 1, self.messages)

    def test_cpu_ignores_batch_switch(self):
        from .test_native_cpu import fixture
        for target in self.service.snapshot.targets:
            Path(target.hash_file).write_text(fixture(), encoding="ascii")
        (self.root / "dict.txt").write_bytes(b"wrongpassphrase\n")
        self.options.update(compute_mode="cpu", cpu_threads=1)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["exhausted"] * 2, self.messages)
        self.batch_query.assert_not_called()
        self.popen.assert_not_called()

    def test_partial_output_is_not_a_password(self):
        target = self.service.snapshot.targets[0]
        worker = _CrackQueueWorker(self.service, str(self.root / "fake.exe"), [0], (), "", self.options)
        plan = worker._build_plan(target, 0)
        session = BatchSession(self.root, plan.exe, lambda *args: None)
        session.prepare([(target, plan)], str(self.root / "dict.txt"))
        output = session.folder / "results.txt"
        output.write_bytes(result(1)[:-2])
        self.assertEqual(session.collect_output(), {})
        output.write_bytes(result(1))
        self.assertIn(target.target_id, session.collect_output())
        worker.rest_schedule.close()
        worker.deleteLater()

    def make_session(self, indexes=(0, 1)):
        worker = _CrackQueueWorker(self.service, str(self.root / "fake.exe"), indexes, (), "", self.options)
        plans = [worker._build_plan(self.service.snapshot.targets[i], i) for i in indexes]
        self.addCleanup(worker.deleteLater)
        self.addCleanup(worker.rest_schedule.close)
        session = BatchSession(self.root, plans[0].exe, lambda *args: None)
        session.prepare([(self.service.snapshot.targets[i], plan) for i, plan in zip(indexes, plans)], str(self.root / "dict.txt"))
        return session, plans

    def test_completed_marker_only_skips_its_own_target(self):
        session, plans = self.make_session()
        DictionaryCompletion(plans[0], (path_key(self.root / "dict.txt"), "")).commit()
        captured = []
        original = self.spawn
        def spawn(args, **kwargs):
            captured.append(Path(args[args.index("-m") + 2]).read_text(encoding="ascii"))
            return original(args, **kwargs)
        self.popen.side_effect = spawn
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(captured), 1)
        self.assertNotIn(f"{1:032x}", captured[0])
        self.assertIn(f"{2:032x}", captured[0])
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["exhausted"] * 2)

    def test_same_members_keep_checkpoint_changed_members_replay_result(self):
        session, plans = self.make_session()
        checkpoint = session.folder / ("batch-" + "a" * 16 + ".restore")
        checkpoint.write_bytes(b"synthetic checkpoint")
        pairs = list(zip(self.service.snapshot.targets, plans))
        session.prepare(pairs, str(self.root / "dict.txt"))
        self.assertTrue(checkpoint.exists())
        (session.folder / "results.txt").write_bytes(result(1))
        restored = BatchSession(self.root, plans[0].exe, lambda *args: None)
        restored.recover()
        self.assertTrue(receipt_for(plans[0], pairs[0][0].target_id)["cracked"])
        restored.prepare(pairs[1:], str(self.root / "dict.txt"))
        self.assertTrue(checkpoint.exists())
        self.assertEqual(len(restored.data["members"]), 2)
        self.assertTrue(receipt_for(plans[0], pairs[0][0].target_id)["cracked"])

    def test_deleted_or_new_attempt_not_revived(self):
        session, plans = self.make_session()
        (session.folder / "results.txt").write_bytes(result(1))
        session.collect_output()
        changed = replace(plans[0], session_name=plans[0].session_name + "-1",
                          session_dir=Path(str(plans[0].session_dir) + "-1"))
        self.assertIsNone(receipt_for(changed, self.service.snapshot.targets[0].target_id))
        self.assertIsNone(receipt_for(plans[0], "new-target-id"))

    def test_runtime_switch_is_frozen_for_current_queue(self):
        second = self.root / "second.txt"
        second.write_bytes(b"wrongpassword\n")
        self.options["dictionaries"].append({"path": str(second), "enabled": True})
        self.assertTrue(self.service.start_async(self.options))
        self.service.update_preferences(dict(self.options, gpu_dictionary_batch=False))
        self.assertTrue(self.service._worker._options["gpu_dictionary_batch"])
        self.finish()
        self.assertEqual(len(self.args), 2)

    def test_result_during_cancel_is_saved_but_others_not_completed(self):
        from .hashcat_runner import HashcatRunner
        def stop(runner, title, job_text=""):
            (runner.plan.session_dir / "results.txt").write_bytes(result(1))
            self.service._worker._cancel.set()
            runner.request_stop()
            return ""
        with patch.object(HashcatRunner, "_drain", stop):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "cracked", self.messages)
        self.assertIn(self.service.snapshot.targets[1].status, {"pending", "interrupted"})
        self.assertFalse(list(self.root.glob("session-*/dictionary-*.exhausted")))

    def test_unknown_cache_file_retained(self):
        session, plans = self.make_session()
        unknown = session.folder / "user-file.txt"
        unknown.write_bytes(b"must stay")
        with self.assertRaises(ValueError):
            session.prepare([(self.service.snapshot.targets[0], plans[0])], str(self.root / "dict.txt"))
        self.assertEqual(unknown.read_bytes(), b"must stay")

    def test_presets_complete_per_target_in_dictionary_order(self):
        second = self.root / "second.txt"
        second.write_bytes(b"wrongpassword\n")
        self.options.update(preset_sequential=False, selected_dictionary_presets=["p1", "p2"],
            dictionary_presets=[
                {"id": "p1", "name": "First", "dictionaries": self.options["dictionaries"]},
                {"id": "p2", "name": "Second", "dictionaries": [{"path": str(second), "enabled": True}]}])
        targets = self.service.snapshot.targets
        self.service.snapshot = replace(self.service.snapshot, targets=(
            replace(targets[0], completed_preset_ids=("p1",)), targets[1]))
        inputs = []
        original = self.spawn
        def spawn(args, **kwargs):
            inputs.append((Path(args[-1]).name, Path(args[args.index("-m") + 2]).read_text(encoding="ascii")))
            return original(args, **kwargs)
        self.popen.side_effect = spawn
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual([name for name, _ in inputs], ["dict.txt", "second.txt"])
        self.assertNotIn(f"{1:032x}", inputs[0][1])
        self.assertIn(f"{2:032x}", inputs[0][1])
        for target in self.service.snapshot.targets:
            self.assertEqual(set(target.completed_preset_ids), {"p1", "p2"}, self.messages)
            self.assertEqual(target.status, "exhausted")

    def test_completed_batch_delivers_history_and_persists_roster(self):
        from .state_store import CrackStateStore
        targets = self.service.snapshot.targets
        manager = CaptureSettingsManager(self.root / "saved-settings.json")
        self.service.configure_state(manager)
        targets = tuple(replace(t, ssid=f"fixture{i}", ssid_hex=f"fixture{i}".encode().hex(),
                                bssid="02:11:22:33:44:55") for i, t in enumerate(targets, 1))
        for i, target in enumerate(targets, 1):
            Path(target.hash_file).write_text(record(i, target.ssid.encode()), encoding="ascii")
        self.service.snapshot = replace(self.service.snapshot, targets=targets)
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.service.history.records), 2, self.messages)
        saved = CrackStateStore(manager).load_state()
        self.assertEqual(len(saved["targets"]), 2)
        self.assertTrue(all(t["status"] == "exhausted" for t in saved["targets"]))
        self.assertEqual(saved["completion_outbox"], [])


class HashcatBatchProtocolTests(unittest.TestCase):
    def test_bundled_show_maps_two_real_synthetic_pmkids(self):
        from modules.platform_services.process_capture import capture_process
        exe = Path(__file__).resolve().parents[2] / "bin" / "hashcat" / "hashcat.exe"
        if not exe.is_file():
            self.skipTest("Bundled hashcat unavailable")
        members, pots, expected = [], [], {}
        for number, ssid in enumerate((b"synthetic:test", b"synthetic\xff"), 1):
            password = b"test-password" + str(number).encode()
            pmk = hashlib.pbkdf2_hmac("sha1", password, ssid, 4096, 32)
            digest = hmac.new(pmk, b"PMK Name" + bytes.fromhex("0211223344550266778899aa"), "sha1").digest()[:16]
            line = record(int.from_bytes(digest, "big"), ssid).strip()
            members.append({"target_id": str(number), "records": [line]})
            pots.append(pmk.hex().encode() + b"*" + ssid.hex().encode() + b"\t" + password + b"\n")
            expected[str(number)] = password
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            hashes, potfile = root / "synthetic.22000", root / "synthetic.potfile"
            hashes.write_text("\n".join(m["records"][0] for m in members) + "\n", encoding="ascii")
            potfile.write_bytes(b"".join(pots))
            done = capture_process([str(exe), "--show", "-m", "22000", "--potfile-path", str(potfile),
                "--outfile-format", "1,3", "--separator", "\t", "--quiet", "--logfile-disable", str(hashes)],
                Event(), timeout=10, output_limit=65536, cwd=str(exe.parent))
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertEqual(parse_results(done.stdout, members), expected)
