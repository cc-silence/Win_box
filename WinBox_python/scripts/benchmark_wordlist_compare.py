"""对比模式同机串行/并行基准；仅生成并清理独占临时合成字典。"""

import argparse
from dataclasses import replace
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules.crack_services.wordlist_operations import WordlistRequest, run_wordlist_operation
from modules.crack_services import wordlist_entry_store as entries
from modules.crack_services.wordlist_resume import discard_checkpoint


def digest_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(rows, report_path, baseline=None):
    """记录实际耗时、进程数、输出哈希与计数，不用小样本外推吞吐。"""
    started = time.monotonic()
    state = dict(pid=os.getpid(), started=datetime.now().isoformat(), rows=rows,
                 status="running", phase="generate", runs=[], deadline_seconds=1800)
    def save():
        state["elapsed_seconds"] = round(time.monotonic() - started, 3)
        report_path.write_text(json.dumps(state, ensure_ascii=True, indent=2), encoding="utf-8")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    save()
    try:
        with tempfile.TemporaryDirectory(prefix="winbox-compare-bench-", dir=ROOT / "build") as folder:
            root = Path(folder)
            files = []
            for number, start in enumerate((0, rows // 2, rows)):
                path = root / f"input-{number}.txt"
                with path.open("wb", buffering=1024 * 1024) as output:
                    for offset in range(0, rows + number, 8192):
                        end = min(rows + number, offset + 8192)
                        output.write(b"".join((f"{i:012d}-" + "abcdef0123456789" * 3 + "\n").encode()
                                              for i in range(start + offset, start + end)))
                        if time.monotonic() - started > 1800:
                            raise TimeoutError("benchmark deadline")
                files.append(path)
                state["generated_files"] = number + 1
                save()
            state["input_bytes"] = sum(path.stat().st_size for path in files)
            original_plan = entries.resource_plan
            def serial_plan(request, size):
                _, cache = original_plan(request, size)
                return 1, cache
            expected = None
            baseline_seconds = None
            if baseline is not None:
                prior = json.loads(baseline.read_text(encoding="utf-8"))
                if prior["rows"] != rows or prior["input_bytes"] != state["input_bytes"]:
                    raise ValueError("baseline input differs")
                serial = next(run for run in prior["runs"] if run["mode"] == "serial")
                expected = (serial["hashes"], serial["counts"])
                baseline_seconds = serial["seconds"]
                state["baseline"] = str(baseline)
            for mode in (("parallel",) if baseline is not None else ("serial", "parallel")):
                state["phase"] = mode
                save()
                out = root / mode
                request = WordlistRequest("compare", (str(files[0]),), str(out),
                    targets=tuple(map(str, files[1:])), memory_mb=512, performance="high",
                    compare_inner_dedup=True, timeout_seconds=1200,
                    resume_dir=str(out / (".wordlist-resume-" + ("a" if mode == "serial" else "b") * 32)))
                last = 0
                def progress(value):
                    nonlocal last
                    now = time.monotonic()
                    if now - started > 1800:
                        raise TimeoutError("benchmark deadline")
                    if "phase" in value and now - last >= 5:
                        state["progress"] = {key: value.get(key) for key in ("phase", "current", "total")}
                        last = now
                        save()
                begin = time.perf_counter()
                with patch.object(entries, "resource_plan", serial_plan if mode == "serial" else original_plan):
                    result = run_wordlist_operation(request, None, progress)
                elapsed = time.perf_counter() - begin
                hashes = [digest_file(Path(path)) for path in result["files"]]
                counts = {key: result[key] for key in ("input_lines", "output_lines", "duplicate_lines", "filtered_lines")}
                current = (hashes, counts)
                if expected is not None and current != expected:
                    raise AssertionError("serial/parallel output differs")
                expected = current
                state["runs"].append(dict(mode=mode, seconds=round(elapsed, 3),
                    workers=result["compare_workers"], worker_pids=result["compare_worker_pids"],
                    worker_cpu_seconds=result["compare_worker_cpu_seconds"], hashes=hashes, counts=counts))
                discard_checkpoint(request)
                save()
            state["status"] = "passed"
            state["speedup"] = (baseline_seconds or state["runs"][0]["seconds"]) / state["runs"][-1]["seconds"]
    except BaseException as exc:
        state.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        state["completed"] = datetime.now().isoformat()
        save()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=6000000)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    options = parser.parse_args()
    run(options.rows, options.report, options.baseline)
