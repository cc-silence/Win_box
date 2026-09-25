"""BOM 驱动的严格流式读取；无 BOM 不猜编码，不丢弃或修剪密码。"""

import codecs


BOMS = ((codecs.BOM_UTF32_LE, "utf-32-le", 4),
        (codecs.BOM_UTF32_BE, "utf-32-be", 4),
        (codecs.BOM_UTF16_LE, "utf-16-le", 2),
        (codecs.BOM_UTF16_BE, "utf-16-be", 2),
        (codecs.BOM_UTF8, "utf-8", 1))


def encoding_of(stream):
    """查看文件首 BOM，不移动流位置；UTF-32 必须先于 UTF-16 匹配。"""
    prefix = stream.peek(4)
    for bom, encoding, width in BOMS:
        if prefix.startswith(bom):
            return bom, encoding, width
    return b"", None, 1


def blocks(stream, control, chunk, encoding=None):
    """分块严格校验字符，允许跨块码点；失败只报编码与位置，不回显正文。"""
    decoder = codecs.getincrementaldecoder(encoding)(errors="strict") if encoding else None
    offset = stream.tell()
    while True:
        control.check()
        data = stream.read(chunk)
        if decoder:
            try:
                decoder.decode(data, final=not data)
            except UnicodeError:
                from .wordlist_operations import WordlistEncodingError
                raise WordlistEncodingError(f"{encoding} 编码无效（读取位置约 {offset} 字节）；请修复来源编码后重试，源文件未修改。") from None
        if not data:
            return
        yield data
        offset += len(data)


def raw_records(item, control, start_offset=0):
    """返回 UTF-8 比较键及原始编码行；严格保留换行以外的全部字符。"""
    from . import wordlist_operations as engine
    with engine._source(item) as stream:
        bom, encoding, width = encoding_of(stream)
        stream.read(len(bom))
        if start_offset:
            stream.seek(start_offset)
        newline = "\n".encode(encoding) if encoding else b"\n"
        pending = b""
        tolerant = control.allow_missing_sources
        # 去重按行解码；错误行仍返回原始长度，以便下一行及断点位置正确推进。
        def key(raw):
            try:
                return _key(raw, encoding, engine._MAX_LINE)
            except UnicodeError:
                if not tolerant:
                    raise
                return None

        for block in blocks(stream, control, engine._CHUNK, None if tolerant else encoding):
            pending += block
            start = 0
            while True:
                end = pending.find(newline, start)
                while end >= 0 and end % width:
                    end = pending.find(newline, end + 1)
                if end < 0:
                    break
                end += width
                raw = pending[start:end]
                yield key(raw), raw
                start = end
            pending = pending[start:]
            if len(pending) > 4 * engine._MAX_LINE + 8:
                raise ValueError("去重单行超过 1 MiB UTF-8 内容；请检查格式或使用拆分。")
        if pending:
            yield key(pending), pending


def _key(raw, encoding, limit):
    value = raw.decode(encoding).encode("utf-8") if encoding else raw
    if value.endswith(b"\n"):
        value = value[:-1]
        if value.endswith(b"\r"):
            value = value[:-1]
    if len(value) > limit:
        raise ValueError("去重单行超过 1 MiB UTF-8 内容；请检查格式或使用拆分。")
    return value


def concatenate(items, output, control, counts):
    """按来源顺序单遍合并，Unicode 转 UTF-8；缺失行边界时补足而不吞末尾 CR。"""
    from . import wordlist_operations as engine
    total = sum(item[1][2] for item in items)
    consumed = 0
    prefix = b""
    started = marked = False
    with output.open("xb", buffering=engine._CHUNK) as destination:
        def write(data, final=False):
            nonlocal prefix, started, marked
            if not started:
                prefix += data
                if len(prefix) < 4 and not final:
                    return
                data, prefix = prefix, b""
                marked = any(data.startswith(bom) for bom, _, _ in BOMS)
                if marked:
                    destination.write(codecs.BOM_UTF8)
                started = True
            destination.write(data)

        control.report("合并中", 0, total, "按来源顺序读取并写入。")
        for item in items:
            with engine._source(item) as stream:
                bom, encoding, _ = encoding_of(stream)
                stream.read(len(bom))
                consumed += len(bom)
                decoder = codecs.getincrementaldecoder(encoding)(errors="strict") if encoding else None
                last = b""
                # blocks 完成严格校验；单独解码器负责 UTF-8 输出及跨块码点。
                for block in blocks(stream, control, engine._CHUNK, encoding):
                    data = decoder.decode(block).encode("utf-8") if decoder else block
                    write(data)
                    if data:
                        last = data[-1:]
                    counts["input_lines"] += data.count(b"\n")
                    consumed += len(block)
                    control.report("合并中", consumed, total, "字节；带 BOM 的 Unicode 转为 UTF-8，保留重复与来源顺序。")
                if decoder:
                    write(decoder.decode(b"", final=True).encode("utf-8"))
                if last and last != b"\n":
                    write(b"\r\n" if last == b"\r" else b"\n")
                    counts["input_lines"] += 1
        counts["output_lines"] = counts["input_lines"]
        write(b"", final=True)
    if marked:
        validate_marked_output(output, control)


def validate_marked_output(path, control):
    """明确 UTF-8 头只用于可严格表示的内容，二进制歧义拒绝发布。"""
    from . import wordlist_operations as engine
    try:
        with path.open("rb") as stream:
            for _ in blocks(stream, control, engine._CHUNK, "utf-8"):
                pass
    except ValueError:
        raise ValueError("结果首行内容与编码 BOM 有歧义，且包含非 UTF-8 字节，无法无损表示为带头文本；未发布结果或替换来源，请先明确转换来源编码。") from None
