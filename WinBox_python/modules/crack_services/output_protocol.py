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
        self.buffer = ""
        self.seen = set()
        self.escape = ""
        self.after_cr = False

    def feed(self, raw):
        """消费有界字节块，缓存进度可连续无分隔输出。"""
        text = self.escape + self.decoder.decode(raw)
        # ConPTY 输出包含分段的 VT 控制序列，先剥离再交给原有状态协议。
        text = re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\^_])", "", text)
        pending = text.rfind("\x1b")
        self.escape = text[pending:][-4096:] if pending >= 0 else ""
        text = text[:pending] if pending >= 0 else text
        if text:
            if self.after_cr and text.startswith("\n"):
                text = text[1:]
            self.after_cr = text.endswith("\r")
            self.buffer += text.replace("\r\n", "\n")
        for marker, phase in self.PHASES.items():
            if marker in self.buffer and marker not in self.seen:
                self.seen.add(marker)
                self.preparation(phase, 0, None)
        while True:
            match = self.CACHE.search(self.buffer)
            newline = re.search(r"[\r\n]", self.buffer)
            if match and (not newline or match.end() <= newline.start()):
                self.line(self.buffer[:match.end()])
                self.preparation("字典缓存准备", int(match[1]), min(100.0, float(match[2])))
                self.buffer = self.buffer[match.end():]
            elif newline:
                self.line(self.buffer[:newline.start()])
                self.buffer = self.buffer[newline.end():]
            else:
                break
        self.buffer = self.buffer[-16384:]

    def finish(self):
        """退出前刷新最后一个没有换行的状态。"""
        self.buffer += self.decoder.decode(b"", final=True)
        if self.buffer:
            self.line(self.buffer)
        self.buffer = ""
