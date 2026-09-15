"""独立分区写入进程：完整字节判重，按总检查点世代提交或回滚。"""

from contextlib import ExitStack, closing
import multiprocessing
from multiprocessing.connection import wait
import os
import sqlite3
from threading import Event, Thread
import time

from ..platform_services.wordlist_priority import apply_wordlist_priority


def shard_path(stage, index):
    return stage / f"entries-{index:02d}.sqlite"


def _open_shard(stage, index, epoch, invalid, cache_kib, fresh):
    """校验分区身份；总进度未确认的世代必须撤回，不能当作已处理。"""
    from .wordlist_operations import _plain_path
    path = _plain_path(shard_path(stage, index))
    for suffix in ("-journal", "-wal", "-shm"):
        _plain_path(str(path) + suffix)
    if not fresh and not path.is_file():
        raise ValueError(f"去重分区丢失：{path}；请取消旧任务后重新开始。")
    db = sqlite3.connect(str(path), timeout=5)
    try:
        db.execute("PRAGMA synchronous=FULL")
        db.execute(f"PRAGMA cache_size=-{cache_kib}")
        db.execute("PRAGMA temp_store=FILE")
        if fresh:
            db.execute("CREATE TABLE IF NOT EXISTS meta(owner TEXT, shard INTEGER, epoch INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY, value BLOB UNIQUE NOT NULL, tag INTEGER NOT NULL, born INTEGER NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS entry_sources ON entries(tag)")
            db.execute("CREATE INDEX IF NOT EXISTS entry_epochs ON entries(born)")
            if not db.execute("SELECT 1 FROM meta").fetchone():
                if db.execute("SELECT 1 FROM entries LIMIT 1").fetchone():
                    raise ValueError(f"去重分区缺失身份记录：{path}")
                db.execute("INSERT INTO meta VALUES (?,?,0)", (stage.name, index))
        rows = db.execute("SELECT owner,shard,epoch FROM meta").fetchall()
        if len(rows) != 1 or rows[0][:2] != (stage.name, index) or rows[0][2] not in (epoch, epoch + 1):
            raise ValueError(f"去重分区检查点不匹配：{path}；请取消旧任务后重新开始。")
        db.execute("DELETE FROM entries WHERE born>?", (epoch,))
        db.executemany("DELETE FROM entries WHERE tag=?", ((tag,) for tag in invalid))
        db.execute("UPDATE meta SET epoch=?", (epoch,))
        db.commit()
        return db
    except BaseException:
        db.close()
        raise


def writer_main(pipe, stage, indices, epoch, invalid, cache_kib, fresh, performance):
    """一进程独占若干分区；父进程退出时合作回滚，超时由系统终止自身。"""
    parent = multiprocessing.parent_process()
    finished, orphaned = Event(), Event()

    def watch_parent():
        if parent is not None:
            wait([parent.sentinel])
            orphaned.set()
            if not finished.wait(5):
                os._exit(1)

    Thread(target=watch_parent, daemon=True).start()
    try:
        apply_wordlist_priority(performance)
        with ExitStack() as stack:
            databases = {index: stack.enter_context(closing(_open_shard(
                stage, index, epoch, invalid, max(64, cache_kib // len(indices)), fresh)))
                for index in indices}
            for db in databases.values():
                db.set_progress_handler(lambda: int(orphaned.is_set()), 10000)
            pipe.send((True, os.getpid()))
            while not orphaned.is_set():
                handles = [pipe] + ([parent.sentinel] if parent is not None else [])
                ready = wait(handles)
                if parent is not None and parent.sentinel in ready:
                    break
                command, payload = pipe.recv()
                if command == "close":
                    pipe.send((True, None))
                    break
                if command == "insert":
                    tag, batches = payload
                    inserted = 0
                    started = time.process_time()
                    for index, keys in batches.items():
                        db = databases[index]
                        before = db.total_changes
                        db.executemany("INSERT OR IGNORE INTO entries(value,tag,born) VALUES (?,?,?)",
                                       ((key, tag, epoch + 1) for key in sorted(keys)))
                        inserted += db.total_changes - before
                    reply = (inserted, time.process_time() - started)
                elif command == "prepare":
                    if payload != epoch + 1:
                        raise ValueError("分区提交世代不连续")
                    for db in databases.values():
                        db.execute("UPDATE meta SET epoch=?", (payload,))
                        db.commit()
                    reply = None
                elif command == "accept":
                    accepted, invalid = payload
                    if accepted != epoch + 1:
                        raise ValueError("分区确认世代不连续")
                    epoch = accepted
                    for db in databases.values():
                        db.executemany("DELETE FROM entries WHERE tag=?", ((tag,) for tag in invalid))
                        db.commit()
                    reply = None
                else:
                    raise ValueError("未知去重进程命令")
                pipe.send((True, reply))
    except (EOFError, BrokenPipeError):
        pass  # 协调进程已退出，关闭连接会撤回尚未提交的事务。
    except BaseException as exc:
        try:
            pipe.send((False, f"{type(exc).__name__}: {exc}"))
        except (EOFError, BrokenPipeError, OSError):
            pass  # 错误接收端已退出，没有其他可写入的任务通道。
    finally:
        finished.set()
        pipe.close()
