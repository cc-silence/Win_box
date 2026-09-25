"""GPU-only preset/dictionary/target scheduling, with per-target completion."""

from dataclasses import replace
from functools import partial
from pathlib import Path

from .dictionary_availability import path_key
from .dictionary_completion import DictionaryCompletion
from .gpu_batch_results import NameBatchCompletion, receipt_for
from .gpu_batch_runner import BatchHashcatRunner
from .hashcat_runner import HashcatRunner
from .preset_completion import PresetCompletion


def run_gpu_batches(worker, recovery, plans, rounds, session, *, name_candidates=()):
    worker._round_started, worker._round_emitted = {}, set()
    rounds = rounds or [("", "全部已选字典", tuple(worker._dictionaries))]
    failures = {}
    completions = {}
    positions = {target.target_id: pos for pos, target in enumerate(worker._targets)}
    stopped = False
    queue_total = sum(len(sources) for _, _, sources in rounds) + bool(name_candidates)

    def finish(pos, box):
        target = worker._targets[pos]
        worker._emit_target_done(dict(box, target_id=target.target_id, hash_file=target.hash_file,
                                      index=worker._indexes[pos], cancelled=bool(box.get("cancelled") or worker._cancel.is_set())))

    def found(identity):
        pos = positions[identity]
        if identity in worker._round_emitted:
            return
        receipt = receipt_for(plans[pos], identity)
        if receipt is None:
            raise ValueError("GPU result receipt missing; batch not committed")
        finish(pos, receipt)

    def started(live, queue_index):
        for pos in live:
            worker._round_started[worker._targets[pos].target_id] = pos
        worker.progress.emit({"event": "batch_started", "target_ids": tuple(worker._targets[pos].target_id for pos in live),
                              "job_index": queue_index, "job_total": queue_total})

    def run_single(pos, plan):
        target = worker._targets[pos]
        worker._round_started[target.target_id] = pos
        worker.targetStarted.emit(target.target_id)
        box = recovery.run(worker, plan, HashcatRunner)
        worker._failed_jobs.extend(box.get("failed_jobs", ()))
        if box.get("cracked"):
            finish(pos, box)
        elif box.get("error"):
            failures[pos] = box["error"]
        if box.get("cancelled"):
            worker._cancel.set()
        return box

    def alive(pos):
        return worker._targets[pos].target_id not in worker._round_emitted and pos not in failures

    def run_source(source, live, proofs, queue_index, *, names=()):
        nonlocal stopped
        for offset in range(0, len(live), 128):
            batch = live[offset:offset + 128]
            if worker._cancel.is_set() or stopped:
                break
            started(batch, queue_index)
            label = f"信号名称（{len(names)} 个去重名称）" if names else Path(source).name
            worker.message.emit(f"GPU 批量字典 {queue_index}/{queue_total}：{label}，{len(batch)} 个信号。", "info")
            plan = session.prepare([(worker._targets[pos], plans[pos]) for pos in batch], source, name_candidates=names)
            factory = partial(BatchHashcatRunner, session=session, on_found=found,
                              queue_index=queue_index, queue_total=queue_total)
            box = recovery.run(worker, plan, factory)
            session.verify_inputs()
            if box.get("cancelled"):
                worker._cancel.set()
            worker._failed_jobs.extend(box.get("failed_jobs", ()))
            for pos in batch:
                if not alive(pos):
                    continue
                if box.get("error"):
                    failures[pos] = box["error"]
                elif box.get("exhausted") and not box.get("incomplete") and not worker._cancel.is_set():
                    proofs[pos].commit()
                    if not names:
                        completions[pos].update()
            worker.progress.emit({"event": "batch_finished"})
            stopped = not recovery.continue_queue(box)

    eligible = [pos for pos, target in enumerate(worker._targets)
                if any(not identity or identity not in target.completed_preset_ids for identity, _, _ in rounds)
                or bool(worker._mask)]
    for pos in eligible:
        if worker._cancel.is_set():
            break
        target, plan = worker._targets[pos], plans[pos]
        completions[pos] = PresetCompletion(plan, worker._options, worker._source_roots,
            lambda ids, identity=target.target_id: worker.progress.emit(
                {"event": "preset_completed", "target_id": identity, "ids": ids}))
        completions[pos].update()
        if plan.mode != "22000":
            worker.message.emit("旧格式信号沿用单信号 GPU 流程；其余 22000 信号使用批量模式。", "info")
            box = run_single(pos, replace(plan, dictionaries=tuple(worker._dictionaries)))
            finish(pos, box)
            if not recovery.continue_queue(box):
                stopped = True
                break
        elif not name_candidates and not worker._dictionaries and not worker._mask:
            finish(pos, {"incomplete": True, "exhausted": False,
                         "note": "没有可用名称候选，且未选择字典或掩码，未执行计算。"})

    stopped = stopped or worker._cancel.is_set()
    if name_candidates and not stopped:
        proofs = {pos: NameBatchCompletion(plans[pos], name_candidates, worker.message.emit)
                  for pos in eligible if alive(pos) and plans[pos].mode == "22000"}
        live = [pos for pos, proof in proofs.items() if not proof.exists()]
        if len(live) < len(proofs):
            worker.message.emit(f"已跳过 {len(proofs) - len(live)} 个信号已完整跑过的名称字典。", "info")
        run_source("", live, proofs, 1, names=name_candidates)
    queue_index = int(bool(name_candidates))
    for round_index, (preset_id, preset_name, sources) in enumerate(rounds, 1):
        if worker._cancel.is_set() or stopped:
            break
        worker.message.emit(f"GPU 批量第 {round_index}/{len(rounds)} 轮预设：{preset_name}。", "info")
        for source in sources:
            queue_index += 1
            if worker._cancel.is_set() or stopped:
                break
            provenance = (path_key(source), "")
            live = [pos for pos in eligible if alive(pos) and plans[pos].mode == "22000"
                    and (not preset_id or preset_id not in worker._targets[pos].completed_preset_ids)
                    and not DictionaryCompletion(plans[pos], provenance).exists()]
            proofs = {pos: DictionaryCompletion(plans[pos], provenance) for pos in live}
            run_source(source, live, proofs, queue_index)

    if worker._mask and not worker._cancel.is_set() and not stopped:
        for pos in eligible:
            if alive(pos):
                box = run_single(pos, replace(plans[pos], dictionaries=(), ssid_candidate=b""))
                if not recovery.continue_queue(box):
                    stopped = True
                    break
    for pos in eligible:
        target = worker._targets[pos]
        if target.target_id in worker._round_emitted:
            continue
        if pos in failures:
            finish(pos, {"error": failures[pos]})
        elif target.target_id in worker._round_started:
            incomplete = stopped or bool(worker._skipped_sources)
            finish(pos, {"exhausted": not incomplete, "incomplete": incomplete})
        elif not worker._cancel.is_set() and not stopped:
            # Every selected dictionary was already durably complete.
            finish(pos, {"exhausted": not worker._skipped_sources, "incomplete": bool(worker._skipped_sources)})
