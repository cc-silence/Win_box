"""预设逐轮跑包顺序回归：合成计划与假恢复，不启动外部进程。"""

import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import MethodType, SimpleNamespace
from unittest.mock import Mock

from .crack_service import _CrackQueueWorker
from .hashcat_runner import HashcatPlan
from .models import CrackTarget
from .timeout_recovery import TimeoutRecovery


def target(identity, ssid, completed=()):
    return CrackTarget(hash_file=f"C:\\t\\{identity}.22000", source=f"C:\\t\\{identity}.cap",
                       mode="22000", ssid=ssid, target_id=identity,
                       completed_preset_ids=tuple(completed))


class PresetSequentialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dicts = {}
        for name in ("first-a.txt", "first-b.txt", "second-a.txt"):
            path = self.root / name
            path.write_bytes(b"password123\n")
            self.dicts[name] = str(path)
        self.options = {
            "preset_sequential": True,
            "selected_dictionary_presets": ["p1", "p2"],
            "dictionary_presets": [
                {"id": "p1", "dictionaries": [
                    {"path": self.dicts["first-a.txt"], "enabled": True},
                    {"path": self.dicts["first-b.txt"], "enabled": True}]},
                {"id": "p2", "dictionaries": [
                    {"path": self.dicts["second-a.txt"], "enabled": True}]},
            ],
            "try_ssid_password": True,
            "mask": "?d?d?d?d",
        }
        self.rounds = [("p1", "first", [self.dicts["first-a.txt"], self.dicts["first-b.txt"]]),
                       ("p2", "second", [self.dicts["second-a.txt"]])]

    def worker(self, targets=None):
        targets = targets or (target("t1", "LongSsidOne"), target("t2", "LongSsidTwo"))
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True,
                             dictionaries=tuple(self.dicts.values()),
                             session_dir=self.root / f"session-{t.target_id}",
                             ssid_candidate=t.ssid.encode())
                 for t in targets]
        fake = SimpleNamespace(
            _indexes=list(range(len(targets))), _targets=targets, _options=self.options,
            _mask="?d?d?d?d", _source_roots={}, _skipped_sources={},
            _failed_jobs=[], _cracked=0, _failed=0, _cancel=Event(),
            message=Mock(), targetStarted=Mock(), targetDone=Mock(), progress=Mock())
        fake._emit_target_done = MethodType(_CrackQueueWorker._emit_target_done, fake)
        fake._build_preset_rounds = MethodType(_CrackQueueWorker._build_preset_rounds, fake)
        return fake

    def test_rounds_run_preset_by_preset_with_single_disposition(self):
        calls = []
        scopes = []

        def run(worker, plan, runner):
            scopes.append(plan.eta_scope)
            calls.append((plan.hash_file, tuple(plan.dictionaries), plan.mask,
                          bool(plan.ssid_candidate)))
            return {"cracked": False, "exhausted": True}

        recovery = SimpleNamespace(run=run, continue_queue=TimeoutRecovery().continue_queue)
        fake = self.worker()
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True,
                             dictionaries=tuple(self.dicts.values()),
                             session_dir=self.root / f"session-{t.target_id}",
                             ssid_candidate=t.ssid.encode())
                 for t in fake._targets]
        _CrackQueueWorker._run_preset_rounds(fake, recovery, plans, self.rounds)
        order = [(Path(h).stem, Path(ds[0]).name if len(ds) == 1 else f"{len(ds)}dicts")
                 for h, ds, _m, _s in calls]
        self.assertEqual(order, [("t1", "2dicts"), ("t2", "2dicts"),
                                 ("t1", "second-a.txt"), ("t2", "second-a.txt")])
        prefix = "\u5f53\u524d\u4fe1\u53f7\u7684\u5f53\u524d\u9884\u8bbe"
        self.assertEqual(scopes, [prefix + "\uff08first\uff09"] * 2
                         + [prefix + "\uff08second\uff09"] * 2)
        # 名称尝试只在首轮，掩码只在末轮。
        self.assertTrue(all(with_name for _, _, _, with_name in calls[:2]))
        self.assertTrue(all(not with_name for _, _, _, with_name in calls[2:]))
        self.assertTrue(all(mask == "" for _, _, mask, _ in calls[:2]))
        self.assertTrue(all(mask == "?d?d?d?d" for _, _, mask, _ in calls[2:]))
        # 每个目标只终局一次：未命中记 exhausted；轮间进入等待。
        waiting = [event.args[0]["target_id"] for event in fake.progress.emit.call_args_list
                   if event.args[0].get("event") == "round_waiting"]
        self.assertEqual(waiting, ["t1", "t2"])
        done = [call.args[0] for call in fake.targetDone.emit.call_args_list]
        self.assertEqual(len(done), 2)
        self.assertTrue(all(not box.get("cracked") and not box.get("error") for box in done))
        self.assertEqual(fake._cracked, 0)

    def test_cracked_target_skips_later_rounds(self):
        def run(worker, plan, runner):
            if plan.hash_file.endswith("t1.22000") and len(plan.dictionaries) == 2:
                return {"cracked": True, "password": "first-pass"}
            return {"cracked": False, "exhausted": True}

        recovery = SimpleNamespace(run=run, continue_queue=TimeoutRecovery().continue_queue)
        fake = self.worker()
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True,
                             dictionaries=tuple(self.dicts.values()),
                             session_dir=self.root / f"session-{t.target_id}",
                             ssid_candidate=t.ssid.encode())
                 for t in fake._targets]
        _CrackQueueWorker._run_preset_rounds(fake, recovery, plans, self.rounds)
        self.assertEqual(fake._cracked, 1)
        done = [call.args[0] for call in fake.targetDone.emit.call_args_list]
        by_target = {box["target_id"]: box for box in done}
        self.assertTrue(by_target["t1"].get("cracked"))
        self.assertFalse(by_target["t2"].get("cracked"))
        self.assertEqual(len(done), 2)

    def test_completed_presets_skipped_on_rerun(self):
        calls = []

        def run(worker, plan, runner):
            calls.append((plan.hash_file, tuple(plan.dictionaries), plan.mask,
                          bool(plan.ssid_candidate)))
            return {"cracked": False, "exhausted": True}

        recovery = SimpleNamespace(run=run, continue_queue=TimeoutRecovery().continue_queue)
        t1 = target("t1", "LongSsidOne", completed=("p1",))
        fake = self.worker((t1, target("t2", "LongSsidTwo")))
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True,
                             dictionaries=tuple(self.dicts.values()),
                             session_dir=self.root / f"session-{t.target_id}",
                             ssid_candidate=t.ssid.encode())
                 for t in fake._targets]
        _CrackQueueWorker._run_preset_rounds(fake, recovery, plans, self.rounds)
        order = [(Path(h).stem, Path(ds[0]).name if len(ds) == 1 else f"{len(ds)}dicts")
                 for h, ds, _m, _s in calls]
        self.assertEqual(order, [("t2", "2dicts"), ("t1", "second-a.txt"), ("t2", "second-a.txt")])
        self.assertEqual(len(fake.targetDone.emit.call_args_list), 2)

    def test_single_error_continues_later_signals(self):
        calls = []

        def run(worker, plan, runner):
            calls.append((plan.hash_file, tuple(plan.dictionaries)))
            if plan.hash_file.endswith("t1.22000") and len(plan.dictionaries) == 2:
                return {"error": "synthetic 首轮失败", "error_scope": "target",
                        "recovery_complete": True, "stop_queue": False}
            return {"cracked": False, "exhausted": True}

        recovery = SimpleNamespace(run=run, continue_queue=TimeoutRecovery().continue_queue)
        fake = self.worker()
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True,
                             dictionaries=tuple(self.dicts.values()),
                             session_dir=self.root / f"session-{t.target_id}",
                             ssid_candidate=t.ssid.encode())
                 for t in fake._targets]
        _CrackQueueWorker._run_preset_rounds(fake, recovery, plans, self.rounds)
        order = [(Path(h).stem, Path(ds[0]).name if len(ds) == 1 else f"{len(ds)}dicts")
                 for h, ds in calls]
        # t1 首轮失败即终局：不中断 t2 的首轮与第二轮，也不让 t1 再跑后续预设。
        self.assertEqual(order, [("t1", "2dicts"), ("t2", "2dicts"),
                                 ("t2", "second-a.txt")])
        done = [call.args[0] for call in fake.targetDone.emit.call_args_list]
        self.assertEqual(len(done), 2)
        self.assertEqual(fake._failed, 1)

    def test_all_selected_presets_already_completed(self):
        def run(worker, plan, runner):
            raise AssertionError("不应执行跑包")

        recovery = SimpleNamespace(run=run, continue_queue=TimeoutRecovery().continue_queue)
        fake = self.worker((target("t1", "S", completed=("p1", "p2")),
                            target("t2", "S2", completed=("p1", "p2"))))
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True,
                             dictionaries=tuple(self.dicts.values()),
                             session_dir=self.root / f"session-{t.target_id}",
                             ssid_candidate=t.ssid.encode())
                 for t in fake._targets]
        _CrackQueueWorker._run_preset_rounds(fake, recovery, plans, self.rounds)
        fake.message.emit.assert_called_once()
        self.assertIn("无需重复", fake.message.emit.call_args[0][0])
        fake.targetDone.emit.assert_not_called()


    def test_build_rounds_excludes_unselected_presets_and_disabled_entries(self):
        self.options["dictionary_presets"].append(
            {"id": "p3", "dictionaries": [
                {"path": self.dicts["first-a.txt"], "enabled": True}]})
        excluded = self.options["dictionary_presets"][0]["dictionaries"][1]
        excluded["enabled"] = False
        fake = self.worker()
        rounds = fake._build_preset_rounds(list(self.dicts.values()))
        ids_and_members = [(preset_id, tuple(Path(p).name for p in members))
                           for preset_id, _name, members in rounds]
        # p3 未勾选不进队列；p1 只带启用的 first-a，p2 保持 second-a。
        self.assertEqual(ids_and_members, [
            ("p1", ("first-a.txt",)),
            ("p2", ("second-a.txt",)),
        ])

    def test_rechecked_unrun_preset_runs_while_completed_skipped(self):
        # 上一轮勾选 p1 并已跑完（completed）；本轮重新勾选 p1+p2，
        # p2 之前没跑过应执行，p1 已跑过应跳过。
        calls = []

        def run(worker, plan, runner):
            calls.append((Path(plan.hash_file).stem,
                          tuple(Path(p).name for p in plan.dictionaries)))
            return {"cracked": False, "exhausted": True}

        recovery = SimpleNamespace(run=run, continue_queue=TimeoutRecovery().continue_queue)
        fake = self.worker((target("t1", "LongSsidOne", completed=("p1",)),
                            target("t2", "LongSsidTwo")))
        plans = [HashcatPlan(hash_file=t.hash_file, cpu_only=True,
                             dictionaries=tuple(self.dicts.values()),
                             session_dir=self.root / f"session-{t.target_id}",
                             ssid_candidate=t.ssid.encode())
                 for t in fake._targets]
        _CrackQueueWorker._run_preset_rounds(fake, recovery, plans, self.rounds)
        # 预设逐轮：p1 轮中 t1 已跑过 p1 被跳过，仅 t2 跑；p2 轮里 t1 先于 t2。
        self.assertEqual(calls, [
            ("t2", ("first-a.txt", "first-b.txt")),
            ("t1", ("second-a.txt",)),
            ("t2", ("second-a.txt",)),
        ])
        self.assertEqual(len(fake.targetDone.emit.call_args_list), 2)

    def test_unfinished_boxes_covers_started_without_done(self):
        # 取消瞬间逃出逐轮循环时，已开始未终局的目标必须补终局，否则快照永久 running。
        fake = self.worker()
        unfinished = MethodType(_CrackQueueWorker._unfinished_boxes, fake)
        fake._round_started = {"t1": 0}
        fake._round_emitted = set()
        boxes = unfinished(True, "")
        self.assertEqual([(box["index"], box["target_id"], box.get("cancelled"), box.get("error")) for box in boxes],
                         [(0, "t1", True, None)])
        # 已补过的不重复；异常原因带入失败盒。
        self.assertEqual(unfinished(True, ""), [])
        fake._round_started = {"t2": 1}
        boxes = unfinished(False, "boom")
        self.assertEqual([(box["index"], box["target_id"], box.get("error")) for box in boxes],
                         [(1, "t2", "boom")])


if __name__ == "__main__":
    unittest.main()
