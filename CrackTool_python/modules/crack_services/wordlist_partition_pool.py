"""分区工作进程池：只传路径和小型状态，密码正文不经过进程管道。"""

from collections import deque
import multiprocessing
from multiprocessing.connection import wait
import os
from threading import Event, Thread
import time

from .wordlist_operations import _Control, WordlistCancelled
from .wordlist_partition_worker import process_partition
from .wordlist_entry_store import resource_plan
from .wordlist_process import SharedCancellation


def partition_resources(request, total_bytes):
    """统一分配总预算，进程数和每个内存集合共同受预算约束。"""
    workers, _ = resource_plan(request, total_bytes)
    workers = min(8, workers)
    available = max(4 * 1024 * 1024, (request.memory_mb - 32 - workers * 24) * 1024 * 1024)
    return workers, max(1024 * 1024, available // workers // 2)


def worker_main(pipe, cancel, stage, request, memory_bytes):
    """独立进程顺序领取分区；主进程消失则取消并在有限时间内退出。"""
    from modules.platform_services.wordlist_priority import apply_wordlist_priority
    parent = multiprocessing.parent_process()
    finished = Event()

    def watch_parent():
        if parent:
            wait([parent.sentinel])
            cancel.set()
            if not finished.wait(5):
                os._exit(1)

    Thread(target=watch_parent, daemon=True).start()
    apply_wordlist_priority(request.performance)
    try:
        while True:
            job = pipe.recv()
            if job is None:
                return
            started = time.process_time()
            control = _Control(request, cancel, lambda value: pipe.send(("progress", value)))
            try:
                result = process_partition(stage, job, memory_bytes, request.save_removed, control)
                result["cpu_seconds"] = time.process_time() - started
                pipe.send(("result", result))
            except (WordlistCancelled, TimeoutError):
                pipe.send(("cancelled", None))
            except Exception as exc:
                pipe.send(("error", f"{type(exc).__name__}: {exc}"))
    except (EOFError, BrokenPipeError):
        pass
    finally:
        finished.set()
        pipe.close()


def run_partitions(stage, jobs, request, control, progress, diagnostics):
    """有界调度；调用方持久确认一个结果后才领取后续工作。"""
    pending = deque(jobs)
    workers, memory_bytes = partition_resources(request, sum(job["size"] for job in jobs))
    diagnostics.update(dedup_workers=workers, dedup_worker_pids=[], dedup_cpu_seconds=0.0)
    if workers == 1:
        while pending:
            job = pending.popleft()
            local = _Control(request, control.event, lambda value: progress(job, value["offset"], value))
            local.deadline = control.deadline
            started = time.process_time()
            result = process_partition(stage, job, memory_bytes, request.save_removed, local)
            diagnostics["dedup_cpu_seconds"] += time.process_time() - started
            yield job, result
            pending.extend(result.get("children", ()))
        return
    context = multiprocessing.get_context("spawn")
    cancel = SharedCancellation(context)
    owned, active = {}, {}
    try:
        for _ in range(min(workers, len(pending))):
            parent, child = context.Pipe()
            process = context.Process(target=worker_main,
                args=(child, cancel, stage, request, memory_bytes), name="WinBoxPartition")
            try:
                process.start()
            except BaseException:
                parent.close()
                child.close()
                raise
            child.close()
            owned[parent] = process
            diagnostics["dedup_worker_pids"].append(process.pid)
        while pending or active:
            control.check()
            for pipe in owned:
                if pipe not in active and pending:
                    job = pending.popleft()
                    pipe.send(job)
                    active[pipe] = job
            handles = list(active) + [process.sentinel for process in owned.values()]
            ready = wait(handles, timeout=.2)
            for pipe in list(active):
                if pipe not in ready:
                    continue
                kind, value = pipe.recv()
                job = active[pipe]
                if kind == "progress":
                    progress(job, value["offset"], value)
                elif kind == "result":
                    del active[pipe]
                    diagnostics["dedup_cpu_seconds"] += value.get("cpu_seconds", 0)
                    yield job, value
                    pending.extend(value.get("children", ()))
                elif kind == "cancelled":
                    raise WordlistCancelled("分区任务已取消，检查点保留。")
                else:
                    raise RuntimeError("分区去重失败：" + str(value))
            for pipe, process in owned.items():
                if process.sentinel in ready:
                    raise RuntimeError(f"分区工作进程异常退出：{process.exitcode}")
        for pipe in owned:
            pipe.send(None)
    finally:
        cancel.set()
        for pipe in owned:
            try:
                pipe.send(None)
            except (BrokenPipeError, EOFError, OSError):
                pass
        deadline = time.monotonic() + 25
        for process in owned.values():
            process.join(max(0, deadline - time.monotonic()))
        for process in owned.values():
            if process.is_alive():
                process.terminate()
                process.join(5)
            process.close()
        for pipe in owned:
            pipe.close()
