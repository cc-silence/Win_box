"""按编码对齐的块扫描拆分；份数两遍、大小单遍读取来源。"""

from bisect import bisect_right
import re

from .wordlist_encoding import blocks, encoding_of


def split_file(item, index, folder, request, control, counts):
    """保留完整行和原编码；极长跨块行必要时只迁移本片尾部，不重读来源。"""
    from . import wordlist_operations as engine
    chunk = engine._CHUNK
    paths = []
    size = item[1][2]
    with engine._source(item) as source:
        bom, encoding, width = encoding_of(source)
    newline = "\n".encode(encoding) if encoding else b"\n"
    pattern = re.compile(re.escape(newline))

    def ends(data):
        return [match.end() for match in pattern.finditer(data) if match.start() % width == 0]

    total_lines = 0
    if request.split_mode == "parts":
        control.report("统计行数", 0, size, f"输入 {index}；字节", force=True)
        consumed, tail = 0, b""
        with engine._source(item) as source:
            source.read(len(bom))
            consumed = len(bom)
            for data in blocks(source, control, chunk, encoding):
                total_lines += data.count(newline) if width == 1 else len(ends(data))
                tail = data[-width:]
                consumed += len(data)
                control.report("统计行数", consumed, size, f"输入 {index}；字节，已统计 {total_lines} 行")
        total_lines += int(bool(tail and tail != newline))
        if not tail and bom:
            total_lines = 1
    actual = min(request.split_value, total_lines) if request.split_mode == "parts" else 0
    base, extra = divmod(total_lines, actual) if actual else (0, 0)
    part = None
    written = part_lines = last_boundary = 0
    consumed = 0

    def new_part():
        nonlocal part, written, part_lines, last_boundary
        if part is not None:
            part.close()
        if len(paths) >= engine._MAX_PARTS:
            raise ValueError(f"输入 {index} 将超过 {engine._MAX_PARTS} 个分片；请提高分片大小。")
        source_path = item[0]
        stem = f"{source_path.stem}_拆分_{len(paths) + 1}"
        path = folder / f"{stem}{source_path.suffix}"
        duplicate = 2
        while path.exists():
            path = folder / f"{stem} ({duplicate}){source_path.suffix}"
            duplicate += 1
        part = path.open("x+b", buffering=chunk)
        paths.append(path)
        prefix = bom if width > 1 or len(paths) == 1 else b""
        part.write(prefix)
        written = last_boundary = len(prefix)
        part_lines = 0

    def move_tail():
        """大小边界落在跨块行内时迁移未结束行，内存始终不超过一个块。"""
        nonlocal part, written
        previous = part
        previous.flush()
        previous.seek(last_boundary)
        remaining = written - last_boundary
        boundary = last_boundary
        part = None
        try:
            new_part()
            while remaining:
                control.check()
                block = previous.read(min(chunk, remaining))
                if not block:
                    raise ValueError("拆分暂存行读取不完整；请检查磁盘。")
                part.write(block)
                written += len(block)
                remaining -= len(block)
            previous.truncate(boundary)
        finally:
            previous.close()

    control.report("拆分文件", 0, size, f"输入 {index}；字节", force=True)
    try:
        with engine._source(item) as source:
            source.read(len(bom))
            consumed = len(bom)
            for data in blocks(source, control, chunk, encoding):
                boundaries = ends(data)
                offset = cursor = 0
                while offset < len(data):
                    control.check()
                    if part is None:
                        new_part()
                    if request.split_mode == "parts":
                        quota = base + (len(paths) <= extra) - part_lines
                        if quota == 0:
                            new_part()
                            continue
                        stop_cursor = min(len(boundaries), cursor + quota)
                        end = boundaries[stop_cursor - 1] if stop_cursor - cursor == quota else len(data)
                    else:
                        capacity = request.split_value - written
                        stop_cursor = bisect_right(boundaries, offset + capacity, lo=cursor)
                        if stop_cursor > cursor:
                            end = boundaries[stop_cursor - 1]
                        elif len(data) - offset <= capacity:
                            end = len(data)
                        elif part_lines:
                            move_tail()
                            continue
                        else:
                            # 本片只有当前长行，流式写到行末，允许单行独占超限分片。
                            end = boundaries[cursor] if cursor < len(boundaries) else len(data)
                            stop_cursor = cursor + int(cursor < len(boundaries))
                    part.write(memoryview(data)[offset:end])
                    written += end - offset
                    number = stop_cursor - cursor
                    part_lines += number
                    counts["input_lines"] += number
                    counts["output_lines"] += number
                    if number:
                        last_boundary = written - (end - boundaries[stop_cursor - 1])
                    offset, cursor = end, stop_cursor
                consumed += len(data)
                control.report("拆分文件", consumed, size, f"输入 {index}；字节，已输出 {counts['output_lines']} 行")
            if part is None and bom:
                new_part()
            if part is not None and (written > last_boundary or not part_lines):
                counts["input_lines"] += 1
                counts["output_lines"] += 1
    finally:
        if part is not None:
            part.close()
    control.report("拆分文件", size, size, f"输入 {index}：实际生成 {len(paths)} 份", force=True)
    return paths
