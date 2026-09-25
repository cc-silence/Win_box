"""独立分区写入进程：完整字节判重，按总检查点世代提交或回滚。"""

from contextlib import ExitStack, closing
import multiprocessing
from multiprocessing.connection import wait
import os
import sqlite3
from threading import Event, Thread
import time

from ..platform_services.wordlist_priority import apply_wordlist_priority
from .wordlist_entry_delta import prepare_delta, install_delta, rollback_delta, clear_delta
from .wordlist_work_activity import SqlActivity


def shard_path(stage, index):
    return stage / f"entries-{index:02d}.sqlite"


def _open_shard(stage, index, epoch, invalid, cache_kib, fresh, membership=False,
                activity=None, interrupted=None):
    """校验分区身份；总进度未确认的世代必须撤回，不能当作已处理。"""
    from .wordlist_operations import _plain_path
    path = _plain_path(shard_path(stage, index))
    for suffix in ("-journal", "-wal", "-shm"):
        _plain_path(str(path) + suffix)
    if not fresh and not path.is_file():
        raise ValueError(f"去重分区丢失：{path}；请取消旧任务后重新开始。")
    steps, last_report = 0, time.monotonic()
    phase = "opening"

    def report():
        if activity is not None:
            activity(dict(shard=index, phase=phase, steps=steps))

    def progress():
        nonlocal steps, last_report
        if interrupted is not None and interrupted():
            return 1
        steps += 10000
        now = time.monotonic()
        if now - last_report >= 1.0:
            report()
            last_report = now
        return 0

    report()
    db = sqlite3.connect(str(path), timeout=5)
    try:
        # 首次访问前安装 SQL 工作回调；阻塞中的系统 I/O 仍受外层无进展期限约束。
        db.set_progress_handler(progress, 10000)
        db.execute("PRAGMA synchronous=FULL")
        db.execute(f"PRAGMA cache_size=-{cache_kib}")
        db.execute("PRAGMA temp_store=FILE")
        if fresh:
            db.execute("CREATE TABLE IF NOT EXISTS meta(owner TEXT, shard INTEGER, epoch INTEGER)")
            if membership:
                # 对比只需成员关系和恢复世代；不维护普通去重的归属、行号及多余索引。
                db.execute("CREATE TABLE IF NOT EXISTS entries(value BLOB PRIMARY KEY, born INTEGER NOT NULL) WITHOUT ROWID")
            else:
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
        delta = prepare_delta(db) if membership else False
        # 世代与总检查点相同，说明提交已获确认；未提交事务由 SQLite 自己回滚。
        # 只有分区先提交、总检查点尚未确认时才撤回未来世代，正常继续不扫描整库。
        if rows[0][2] > epoch:
            phase = "rollback"
            report()
            if interrupted is not None and interrupted():
                raise sqlite3.OperationalError("interrupted")
            if delta:
                rollback_delta(db, epoch)
            else:
                # 旧版没有新增清单，仅首次异常恢复保留原回退线路。
                db.execute("DELETE FROM entries WHERE born>?", (epoch,))
            db.execute("UPDATE meta SET epoch=?", (epoch,))
        if membership:
            if delta:
                clear_delta(db)
            else:
                install_delta(db)
        if not membership:
            db.executemany("DELETE FROM entries WHERE tag=?", ((tag,) for tag in invalid))
        db.commit()
        phase = "ready"
        report()
        db.set_progress_handler(None, 0)
        return db
    except BaseException:
        db.close()
        raise


def writer_main(pipe, stage, indices, epoch, invalid, cache_kib, fresh, performance,
                layout="tagged-v1", stop=None):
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
    def interrupted():
        return orphaned.is_set() or (stop is not None and bool(stop.value))

    def activity(value):
        pipe.send((None, value))
    try:
        if layout not in ("tagged-v1", "membership-v1"):
            raise ValueError("未知去重分区布局")
        membership = layout == "membership-v1"
        apply_wordlist_priority(performance)
        with ExitStack() as stack:
            databases = {index: stack.enter_context(closing(_open_shard(
                stage, index, epoch, invalid, max(64, cache_kib // len(indices)), fresh, membership,
                activity, interrupted)))
                for index in indices}
            work = SqlActivity(activity, interrupted)
            for db in databases.values():
                db.set_progress_handler(work.progress, 10000)
            pipe.send((True, os.getpid()))
            while not orphaned.is_set():
                handles = [pipe] + ([parent.sentinel] if parent is not None else [])
                ready = wait(handles)
                if parent is not None and parent.sentinel in ready:
                    break
                command, payload = pipe.recv()
                work.phase = command
                if command == "close":
                    pipe.send((True, None))
                    break
                if command == "insert":
                    tag, batches = payload
                    inserted = 0
                    started = time.process_time()
                    for index, keys in batches.items():
                        work.shard = index
                        db = databases[index]
                        before = db.total_changes
                        if membership:
                            db.executemany("INSERT OR IGNORE INTO entries(value,born) VALUES (?,?)",
                                           ((key, epoch + 1) for key in sorted(keys)))
                        else:
                            db.executemany("INSERT OR IGNORE INTO entries(value,tag,born) VALUES (?,?,?)",
                                           ((key, tag, epoch + 1) for key in sorted(keys)))
                        inserted += (db.total_changes - before) // (2 if membership else 1)
                    reply = (inserted, time.process_time() - started)
                elif command == "match":
                    remember, batches = payload
                    found = []
                    started = time.process_time()
                    for index, keys in batches.items():
                        work.shard = index
                        db = databases[index]
                        keys.sort()
                        matched = set()
                        for offset in range(0, len(keys), 256):
                            chunk = keys[offset:offset + 256]
                            marks = ",".join("?" for _ in chunk)
                            matched.update(row[0] for row in db.execute(
                                f"SELECT value FROM entries WHERE value IN ({marks})", chunk))
                        found.extend(matched)
                        if remember:
                            statement = ("INSERT INTO entries(value,born) VALUES (?,?)" if membership else
                                         "INSERT INTO entries(value,tag,born) VALUES (?,0,?)")
                            db.executemany(statement, ((key, epoch + 1) for key in keys if key not in matched))
                    reply = (found, time.process_time() - started)
                elif command == "prepare":
                    if payload != epoch + 1:
                        raise ValueError("分区提交世代不连续")
                    for index, db in databases.items():
                        work.shard = index
                        db.execute("UPDATE meta SET epoch=?", (payload,))
                        db.commit()
                        work.advance(force=True)
                    reply = None
                elif command == "accept":
                    accepted, invalid = payload
                    if accepted != epoch + 1:
                        raise ValueError("分区确认世代不连续")
                    epoch = accepted
                    for index, db in databases.items():
                        work.shard = index
                        if membership:
                            clear_delta(db)
                        else:
                            db.executemany("DELETE FROM entries WHERE tag=?", ((tag,) for tag in invalid))
                        db.commit()
                        work.advance(force=True)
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
