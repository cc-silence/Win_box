"""更新页日志末行读取；不把不断增长的补丁日志整份载入内存。"""

from pathlib import Path


def last_nonempty_log_line(path):
    """倒序分块读取 UTF-8 日志的最后一个非空行，不持有文件句柄。

    参数 path 是日志路径；返回去除首尾空白的末行，无内容时返回空字符串。
    副作用：只读文件，读取错误由调用方显示；每块 8 KiB，完整拼接跨块长行，
    保留未写换行的进度和 UTF-8 字符，不缓存可能被截断或替换的旧日志。
    """
    with Path(path).open("rb") as stream:
        position = stream.seek(0, 2)
        pending = b""
        while position:
            size = min(position, 8192)
            position -= size
            stream.seek(position)
            lines = (stream.read(size) + pending).split(b"\n")
            pending = lines[0]
            for raw in reversed(lines[1:]):
                for line in reversed(raw.decode("utf-8", errors="replace").splitlines()):
                    if line.strip():
                        return line.strip()
        for line in reversed(pending.decode("utf-8", errors="replace").splitlines()):
            if line.strip():
                return line.strip()
    return ""
