"""分区去重的有界文件存储；检查点只描述已刷盘的字节边界。"""

from collections import OrderedDict
from pathlib import Path
import os
import struct

from .atomic_json import AtomicJsonSnapshots

HEADER = struct.Struct("<II")


def safe(root, name):
    """仅接受任务目录内的相对路径，并拒绝重解析点。"""
    from .wordlist_operations import _plain_path
    root = _plain_path(root)
    candidate = _plain_path(root / name)
    if candidate == root or root not in candidate.parents:
        raise ValueError("去重恢复路径越界。")
    return candidate


def atomic_json(path, value):
    """复用主、备用原子快照；文件占用不破坏上次检查点。"""
    from .wordlist_operations import _plain_path
    path = _plain_path(path)
    _plain_path(path.with_suffix(".recovery.json"))
    snapshots = AtomicJsonSnapshots(path, dict, label="去重检查点")
    snapshots.load()
    snapshots.save(value)


def has_json(path):
    """主快照被占用时也能发现已提交的备用记录。"""
    return path.is_file() or path.with_suffix(".recovery.json").is_file()


def read_json(path):
    """恢复元数据只解析 JSON，不反序列化可执行对象。"""
    from .wordlist_operations import _plain_path
    path = _plain_path(path)
    _plain_path(path.with_suffix(".recovery.json"))
    result = AtomicJsonSnapshots(path, dict, label="去重检查点").load()
    if result is None:
        raise FileNotFoundError(path)
    return result


def records(path, offset=0):
    """流式读取完整比较键及来源编号，返回下一条记录的字节位置。"""
    from .wordlist_operations import _MAX_LINE, _plain_path
    with _plain_path(path).open("rb", buffering=262144) as stream:
        stream.seek(offset)
        position = offset
        while True:
            head = stream.read(HEADER.size)
            if not head:
                return
            if len(head) != HEADER.size:
                raise ValueError("去重分区记录头不完整。")
            tag, length = HEADER.unpack(head)
            if length > _MAX_LINE:
                raise ValueError("去重分区记录长度无效。")
            key = stream.read(length)
            if len(key) != length:
                raise ValueError("去重分区记录内容不完整。")
            position += HEADER.size + length
            yield tag, key, position


def write_record(stream, tag, key):
    """完整密码字节入分区；哈希值不作为密码内容保存。"""
    stream.write(HEADER.pack(tag, len(key)))
    stream.write(key)


class AppendFiles:
    """有限数量的缓冲追加流；维护长度，检查点同步全部改动文件。"""

    def __init__(self, root, sizes=None, maximum=16):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.sizes = dict(sizes or {})
        self.maximum = maximum
        self.streams = OrderedDict()
        self.dirty = set()

    def append(self, name, data):
        if name not in self.streams:
            if len(self.streams) >= self.maximum:
                self.streams.popitem(last=False)[1].close()
            path = safe(self.root, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.streams[name] = path.open("ab", buffering=65536)
        self.streams.move_to_end(name)
        self.streams[name].write(data)
        self.sizes[name] = self.sizes.get(name, 0) + len(data)
        self.dirty.add(name)

    def record(self, name, tag, key):
        self.append(name, HEADER.pack(tag, len(key)) + key)

    def sync(self):
        self.close()
        for name in self.dirty:
            with safe(self.root, name).open("r+b") as stream:
                stream.flush()
                os.fsync(stream.fileno())
        self.dirty.clear()
        return dict(self.sizes)

    def close(self):
        for stream in self.streams.values():
            stream.close()
        self.streams.clear()


def restore_lengths(root, sizes):
    """丢弃检查点之后追加的尾部；已保存内容缺失时拒绝伪造恢复。"""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for name, length in sizes.items():
        if type(length) is not int or length < 0:
            raise ValueError("去重恢复长度无效。")
        path = safe(root, name)
        if not path.is_file() or path.stat().st_size < length:
            raise ValueError(f"去重恢复文件缺失或截断：{path}")
    for path in root.rglob("*"):
        safe(root, path.relative_to(root))
        if path.is_file():
            name = path.relative_to(root).as_posix()
            if name not in sizes:
                path.unlink()
            elif path.stat().st_size != sizes[name]:
                with path.open("r+b") as stream:
                    stream.truncate(sizes[name])
                    stream.flush()
                    os.fsync(stream.fileno())


def clear_owned(root):
    """只用于已经由上层验证所有权的任务子目录；不接受链接。"""
    import shutil
    from .wordlist_operations import _plain_path
    root = _plain_path(root)
    if root.exists():
        for path in root.rglob("*"):
            _plain_path(path)
        shutil.rmtree(root)
