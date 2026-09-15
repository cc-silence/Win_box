"""断点去重的有界批量写入和无需全量排序的结果读取。"""

from .wordlist_encoding import BOMS


class EntryBatch:
    """同一来源的短批次内精确去重；预算包括键、字典和排序引用的余量。"""

    MAX_RECORDS = 8192

    def __init__(self, memory_mb, workers=1):
        self.max_records = self.MAX_RECORDS * max(1, workers)
        self.limit = min(32 * 1024 * 1024 if workers > 1 else 8 * 1024 * 1024,
                         memory_mb * 1024 * 1024 // 8)
        self.keys = {}
        self.bytes = 0

    def add(self, key):
        if key not in self.keys:
            self.keys[key] = None
            self.bytes += len(key) + 256

    @property
    def full(self):
        return len(self.keys) >= self.max_records or self.bytes >= self.limit

    def flush(self, db, tag):
        """排序只覆盖有界小批次，提高索引局部性；完整字节唯一约束仍最终判重。"""
        if not self.keys:
            return 0
        before = db.total_changes
        db.executemany("INSERT OR IGNORE INTO entries(value, tag) VALUES (?, ?)",
                       ((key, tag) for key in sorted(self.keys)))
        inserted = db.total_changes - before
        self.keys.clear()
        self.bytes = 0
        return inserted


def output_rows(db, tag):
    """只寻找一个无 BOM 的首行；其余按索引顺序流式读取，不生成全量临时排序。"""
    where, parameters = ("tag=? AND ", (tag,)) if tag is not None else ("", ())
    prefix = " OR ".join(f"substr(value,1,{len(bom)})=X'{bom.hex()}'" for bom, _, _ in BOMS)
    first = db.execute(f"SELECT id,value FROM entries WHERE {where}NOT ({prefix}) ORDER BY id LIMIT 1",
                       parameters).fetchone()
    excluded = -1
    if first is not None:
        excluded, value = first
        yield value
    for (value,) in db.execute(f"SELECT value FROM entries WHERE {where}id != ? ORDER BY id",
                              (*parameters, excluded)):
        yield value
