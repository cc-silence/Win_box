"""单任务 spawn 隔离；阻塞管道收进度，事件唤醒取消，期限后仅回收自有子进程。"""

import multiprocessing
from multiprocessing.connection import wait
import os
from threading import Event, Thread
import traceback

from .wordlist_operations import WordlistCancelled, run_wordlist_operation
from modules.platform_services.wordlist_priority import apply_wordlist_priority
from .wordlist_work_activity import SaveActivity

_COMPARE_SAVE_IDLE_SECONDS = 120.0
_COMPARE_SAVE_LIMIT_SECONDS = 15 * 60.0


class SharedCancellation:
    """单向取消标记：Windows 共享单字节读取不加锁，等待者仍由事件唤醒。"""

    def __init__(self, context):
        self._flag = context.RawValue("b", 0)
        self._wake = context.Event()

    def is_set(self):
        return bool(self._flag.value)

    def set(self):
        self._flag.value = 1
        self._wake.set()

    def wait(self, timeout=None):
        return self.is_set() or self._wake.wait(timeout)


class IsolatedProcessTimeout(TimeoutError, RuntimeError):
    """监督期限到达且所属进程已回收；与引擎和清理失败明确分开。"""


class ProcessCancellation(Event):
    """保留标准取消 Event 接口，额外唤醒监督线程以便正常结束时立即回收。"""

    def __init__(self):
        super().__init__()
        self.wake = Event()

    def set(self):
        super().set()
        self.wake.set()


def _child(request, cancel, pipe, operation=None):
    """子进程只运行引擎；不创建 Qt，不发送密码或字典正文。"""
    parent = multiprocessing.parent_process()
    done_reader, done_writer = multiprocessing.Pipe(duplex=False)
    cleaned = Event()

    def send(kind, value):
        """接收端消失即取消计算；终局无接收者时正常完成本地清理。"""
        try:
            pipe.send((kind, value))
        except (BrokenPipeError, EOFError):
            cancel.set()
            if kind == "progress":
                raise WordlistCancelled("任务接收端已关闭。")

    def watch_parent():
        # 父进程异常退出也必须停止文件处理；等待句柄由内核唤醒，无轮询。
        if parent.sentinel in wait([parent.sentinel, done_reader]):
            cancel.set()
            if not cleaned.wait(5):
                os._exit(1)

    watcher = Thread(target=watch_parent, name="WinBoxWordlistParent")
    watcher.start()
    # 监督专用通道，不转发给界面；只有引擎实际工作或完成刷盘步骤才调用。
    cancel.report_activity = lambda value: send("activity", value)
    try:
        priority = apply_wordlist_priority(request.performance)
        send("progress", dict(phase="独立进程已启动", current=0, total=0,
                   detail=f"PID {os.getpid()}；档位 {request.performance}；CPU 优先级 {priority}；I/O 普通"))
        result = (operation or run_wordlist_operation)(request, cancel, lambda value: send("progress", value))
        result.update(worker_pid=os.getpid(), priority_class=priority)
        send("result", result)
    except InterruptedError as exc:
        if cancel.is_set() or isinstance(exc, WordlistCancelled):
            send("cancelled", "字典任务已取消，协作清理完成。")
        else:
            send("error", traceback.format_exc())
    except Exception:
        send("error", traceback.format_exc())
    finally:
        cleaned.set()
        done_writer.send(True)
        watcher.join(5)
        done_reader.close()
        done_writer.close()
        pipe.close()


def run_isolated(request, cancel, progress, operation=None):
    """后台协调子进程；对比断点按实际推进监督保存，其余模式保持原退出策略。"""
    if cancel.is_set():
        raise WordlistCancelled("字典任务已取消。")
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    child_cancel = SharedCancellation(context)
    args = (request, child_cancel, sender) + ((operation,) if operation is not None else ())
    process = context.Process(target=_child, args=args, name="WinBoxWordlist")
    finished = Event()
    forced = Event()
    timed_out = Event()
    watcher = None
    cleanup_seconds = 30 if getattr(request, "resume_dir", "") else 5
    compare_save = getattr(request, "operation", "") == "compare" and bool(getattr(request, "resume_dir", ""))
    saving = SaveActivity()

    def supervise():
        awakened = cancel.wake.wait(request.timeout_seconds)
        if finished.is_set():
            return
        if not awakened:
            timed_out.set()
        child_cancel.set()
        if compare_save:
            if saving.wait(_COMPARE_SAVE_IDLE_SECONDS, _COMPARE_SAVE_LIMIT_SECONDS):
                process.join(5)
        else:
            process.join(cleanup_seconds)
        if process.is_alive():
            forced.set()
            process.terminate()
            process.join(5)

    try:
        process.start()
        sender.close()
        watcher = Thread(target=supervise, name="WinBoxWordlistSupervisor")
        watcher.start()
        outcome, result = None, None
        while True:
            try:
                kind, value = receiver.recv()
            except EOFError:
                break
            if kind == "activity":
                saving.advance()
            elif kind == "progress":
                progress(value)
            else:
                outcome, result = kind, value
        saving.finish()
        process.join(5)
        if process.is_alive():
            raise RuntimeError("字典子进程结束超时；请检查系统资源后重试。")
        if forced.is_set():
            if timed_out.is_set():
                raise IsolatedProcessTimeout("文件任务超过总期限，所属子进程已回收。")
            detail = ("最近成功提交的进度保留，请继续任务或检查输出目录。" if getattr(request, "resume_dir", "")
                      else "输出目录下可能保留本次 .wordlist- 暂存目录，请核对。")
            if compare_save:
                raise RuntimeError("对比任务保存长时间无实际进展或超过保存总期限，已回收；" + detail)
            raise RuntimeError(f"字典子进程未在 {cleanup_seconds} 秒内完成保存或清理，已强制回收；{detail}")
        if timed_out.is_set():
            raise TimeoutError("文件任务超过总期限；请缩小输入后重试。")
        if outcome == "result":
            return result
        if outcome == "cancelled":
            raise WordlistCancelled(result)
        raise RuntimeError(result or f"字典子进程异常退出（{process.exitcode}）；请检查系统资源和磁盘后重试。")
    finally:
        finished.set()
        saving.finish()
        cancel.wake.set()
        if process.pid is not None:
            if process.is_alive():
                child_cancel.set()
                process.join(5)
                if process.is_alive():
                    process.terminate()
                    process.join(5)
            if watcher is not None:
                watcher.join(10)
            process.close()
        receiver.close()
        sender.close()
