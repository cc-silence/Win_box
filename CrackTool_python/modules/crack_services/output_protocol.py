"""解析 Hashcat 7.x 管道输出，支持无换行的缓存事件和分段 UTF-8。"""

import codecs
import re


class HashcatOutputProtocol:
    """按上游 main.c 的事件消息提取进度；缓冲区固定上限，不等待换行。"""

    CACHE = re.compile(r"Dictionary cache building [^\r\n]*?: (\d+) bytes \((\d+(?:\.\d+)?)%\)")
    PHASES = {
        "Initializing backend runtimes": "初始化计算运行时",
        "Initializing backend devices": "初始化计算设备",
        "Initializing device kernels and memory": "准备内核与内存",
        "Starting self-test": "设备自检",
        "Starting autotune": "设备调优",
        "Dictionary cache hit:": "字典缓存命中",
        "Dictionary cache built:": "字典缓存准备完成",
    }

    def __init__(self, line_callback, preparation_callback):
        self.line = line_callback
        self.preparation = preparation_callback
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.seen = set()
        self.escape = ""
        self.after_cr = False
        self.rows = {}
        self.row = self.column = 0
        self.saved_cursor = (0, 0)
        self.dirty = False
        self.cache_mark = None
        self.cache_end = 0
        self.truncated = False
        self.line_count = 0

    @property
    def buffer(self):
        """当前终端行；只用于有界解析及诊断长度，不持有无限输出。"""
        return self.rows.get(self.row, "")

    def next_work_unit(self):
        """Allow genuine preparation events for the next dictionary in one process."""
        self.seen.clear()
        self.cache_mark, self.cache_end = None, 0

    def feed(self, raw):
        """重建 ConPTY 的行和光标覆盖；分段控制码不丢失状态边界。"""
        self._consume(self.decoder.decode(raw))
        self._preparation()

    def _preparation(self):
        for marker, phase in self.PHASES.items():
            if marker in self.buffer and marker not in self.seen:
                self.seen.add(marker)
                self.preparation(phase, 0, None)
        for match in self.CACHE.finditer(self.buffer):
            mark = match[0]
            if match.end() >= self.cache_end and mark != self.cache_mark:
                self.cache_mark = mark
                self.cache_end = match.end()
                self.preparation("字典缓存准备", int(match[1]), min(100.0, float(match[2])))

    def _flush(self, blank=False):
        self._preparation()
        if self.dirty or blank:
            self.line(self.buffer.rstrip())
            self.line_count += 1
        self.dirty = False

    def _move(self, row, column):
        if row != self.row:
            self._flush()
            self.cache_mark, self.cache_end = None, 0
        self.row, self.column = max(0, min(39, row)), max(0, min(16383, column))

    def _newline(self):
        self._flush(blank=not self.after_cr)
        if self.row == 39:
            self.rows = {row - 1: text for row, text in self.rows.items() if row > 0}
        else:
            self.row += 1
        self.column = 0
        self.cache_mark, self.cache_end = None, 0

    def _control(self, sequence):
        """支持状态输出使用的光标、擦除及滚动指令；颜色/模式指令不改正文。"""
        if sequence.startswith("\x1b]"):
            return
        if sequence in ("\x1b7", "\x1b[s"):
            self.saved_cursor = (self.row, self.column)
            return
        if sequence in ("\x1b8", "\x1b[u"):
            self._move(*self.saved_cursor)
            return
        if sequence in ("\x1bD", "\x1bE"):
            self._newline()
            return
        if not sequence.startswith("\x1b["):
            return
        command, params = sequence[-1], sequence[2:-1]
        if not re.fullmatch(r"[0-9;]*", params):
            return
        values = [min(16384, int(value or 0)) for value in params.split(";")]
        n = values[0] or 1
        if command in "Hf":
            self._move(n - 1, (values[1] or 1) - 1 if len(values) > 1 else 0)
        elif command in "ABEFde":
            row = n - 1 if command == "d" else self.row + (-n if command in "AF" else n)
            self._move(row, 0 if command in "EF" else self.column)
        elif command in "CGDa`":
            column = n - 1 if command in "G`" else self.column + (-n if command == "D" else n)
            self._move(self.row, column)
        elif command == "K":
            text = self.buffer
            self.rows[self.row] = ("" if values[0] == 2 else " " * (self.column + 1) + text[self.column + 1:]
                                   if values[0] == 1 else text[:self.column])
            self.dirty |= text != self.buffer
        elif command == "J":
            self._flush()
            if values[0] in (2, 3):
                self.rows.clear()
            else:
                text = self.buffer
                self.rows = {row: line for row, line in self.rows.items()
                             if (row > self.row if values[0] == 1 else row < self.row)}
                self.rows[self.row] = " " * (self.column + 1) + text[self.column + 1:] if values[0] == 1 else text[:self.column]
        elif command in "ST":
            self._flush()
            delta = -n if command == "S" else n
            self.rows = {row + delta: text for row, text in self.rows.items() if 0 <= row + delta < 40}

    def _consume(self, text):
        for char in text:
            if self.escape:
                self.escape += char
                if len(self.escape) > 4096:
                    raise ValueError("终端控制序列超过解析上限，请检查输出协议。")
                complete = ((self.escape.startswith("\x1b]") and (char == "\x07" or self.escape.endswith("\x1b\\")))
                            or (self.escape.startswith("\x1b[") and len(self.escape) > 2 and "@" <= char <= "~")
                            or (len(self.escape) == 2 and char not in "[]"))
                if complete:
                    self._control(self.escape)
                    self.escape = ""
                continue
            if char == "\x1b":
                self.escape = char
                continue
            if char == "\n":
                self._newline()
            elif char == "\r":
                self._flush(blank=not self.buffer)
                self.column = 0
                self.cache_mark, self.cache_end = None, 0
            elif char == "\b":
                self.column = max(0, self.column - 1)
            elif char == "\t":
                self.column = min(16383, (self.column // 8 + 1) * 8)
            elif char >= " ":
                if self.column >= 16384:
                    self.rows[self.row] = self.buffer[-8192:]
                    self.column = 8192
                    self.cache_end = 0
                    self.truncated = True
                line = self.buffer.ljust(self.column)
                self.rows[self.row] = line[:self.column] + char + line[self.column + 1:]
                self.column += 1
                self.dirty = True
            self.after_cr = char == "\r"

    def finish(self):
        """退出前刷新最后一个没有换行的状态。"""
        self._consume(self.decoder.decode(b"", final=True))
        self._flush()
        self.rows.clear()
