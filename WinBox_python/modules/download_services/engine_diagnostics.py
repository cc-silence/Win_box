"""引擎失败诊断：有界缓冲、脱敏及按资源和本次任务时间关联。"""

from collections import deque
import hashlib
import re
from threading import Lock
import time
from urllib.parse import urlsplit, urlunsplit

_URL = re.compile(r"""https?://[^\s<>"']+""", re.I)
_HEADER = re.compile(r'^\d{2}/\d{2}\s|^\d{4}-\d{2}-\d{2}\s')
_SECRET = re.compile(r'authorization|cookie|password|passwd|rpc-secret', re.I)


def _key(url):
    return hashlib.sha256(url.encode('utf-8')).digest()


def _safe_url(match):
    try:
        parts = urlsplit(match.group())
        return urlunsplit((parts.scheme, parts.netloc.rsplit('@', 1)[-1], parts.path, '', ''))
    except ValueError:
        return '[invalid URL omitted]'


class EngineDiagnostics:
    """线程安全地保存近期引擎输出，不写文件也不访问网络。"""
    MAX_BLOCKS = 64
    MAX_BLOCK_CHARS = 8192
    MAX_SNAPSHOT_CHARS = 16384

    def __init__(self):
        self._lock = Lock()
        self._blocks = deque(maxlen=self.MAX_BLOCKS)

    def feed(self, raw):
        """接收一行字节输出，脱敏后加入有界缓冲，返回 None。"""
        line = raw.decode('utf-8', errors='replace').strip()
        if not line:
            return
        keys = {_key(match.group()) for match in _URL.finditer(line)}
        safe = '[sensitive field omitted]' if _SECRET.search(line) else _URL.sub(_safe_url, line)
        with self._lock:
            if not self._blocks or _HEADER.match(line):
                self._blocks.append([time.monotonic(), set(), ''])
            block = self._blocks[-1]
            remaining = self.MAX_BLOCK_CHARS - len(block[2])
            if remaining > 0:
                block[1].update(keys)
                block[2] += (safe + '\n')[:remaining]

    def snapshot(self, url=None, since=0):
        """按原始地址和单调时间返回限长文本；不修改缓冲。"""
        key = _key(url) if url is not None else None
        with self._lock:
            blocks = [text for stamp, keys, text in self._blocks
                      if stamp >= since and (key is None or key in keys)]
        return ''.join(blocks)[-self.MAX_SNAPSHOT_CHARS:].strip()
