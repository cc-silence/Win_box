"""成员索引的短期撤回清单；只记录检查点之间新增的完整密码字节。"""


def prepare_delta(db):
    """查询能力标记；半套结构不能按旧版兼容，否则可能漏撤回数据。"""
    names = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('entry_delta','entry_delta_insert')")}
    if names and len(names) != 2:
        raise ValueError("去重分区撤回清单不完整，原检查点保留。")
    return bool(names)


def install_delta(db):
    """旧版完成必要回退后安装；不扫描或复制已确认的历史密码。"""
    if not db.in_transaction:
        db.execute("BEGIN")
    db.execute("CREATE TABLE entry_delta(value BLOB PRIMARY KEY, born INTEGER NOT NULL) WITHOUT ROWID")
    db.execute("CREATE TRIGGER entry_delta_insert AFTER INSERT ON entries BEGIN "
               "INSERT INTO entry_delta(value,born) VALUES (new.value,new.born); END")


def rollback_delta(db, epoch):
    """按清单定位主键；保留旧版曾确认但尚未清理的清单项对应的密码。"""
    db.execute("DELETE FROM entries WHERE value IN "
               "(SELECT value FROM entry_delta WHERE born>?)", (epoch,))


def clear_delta(db):
    """仅在主检查点确认后清理；崩溃时随所在 SQLite 事务一起回滚。"""
    db.execute("DELETE FROM entry_delta")
