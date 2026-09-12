"""当前目标剩余工作账本；只读元数据和已完成统计，不预扫描字典内容。"""

import os
import re
import time
from pathlib import Path

from .dictionary_completion import DictionaryCompletion
from .dictionary_sources import ARCHIVE_SUFFIXES
from .progress_metrics import format_duration


class CurrentTargetEta:
    """在 runner 线程聚合当前目标，未知成员保留未知；缓存只记录正常完整运行。"""

    def __init__(self, plan, callback, cancel):
        self.plan, self.callback, self.cancel = plan, callback, cancel
        self.remaining = {}
        self.keys = {}
        self.index = 0
        self.current_key = None
        self.current_eta = ""
        self.rate = 0.0
        self.total = 0
        self.current = 0
        self.sample = None
        self.paused = False
        self.computing = False
        self.detail = ""
        self.last_payload = {}
        self.approximate = plan.cpu_only

    def prepare(self):
        """只 stat 普通字典；完成记录沿用执行器身份，压缩来源不提前展开。"""
        target = Path(self.plan.hash_file)
        stamp = target.stat()
        context = (str(target.resolve()), stamp.st_size, stamp.st_mtime_ns,
                   self.plan.mode, self.plan.device_ids, self.plan.workload, self.plan.cpu_only)
        started = time.monotonic()
        for index, name in enumerate(self.plan.dictionaries, 1):
            if self.cancel.is_set():
                raise InterruptedError()
            if time.monotonic() - started > 120:
                raise TimeoutError("剩余字典元数据读取超过两分钟，请检查存储设备。")
            path = Path(name)
            if path.suffix.lower() in ARCHIVE_SUFFIXES:
                self.remaining[index] = None
                continue
            provenance = (os.path.normcase(str(path.resolve())), "")
            if DictionaryCompletion(self.plan, provenance).exists():
                self.remaining[index] = 0
                continue
            stamp = path.stat()
            key = (context, str(path.resolve()), stamp.st_size, stamp.st_mtime_ns)
            self.keys[index] = key
            stats = self.plan.eta_stats.get(key, {})
            self.remaining[index] = stamp.st_size if self.plan.cpu_only else stats.get("total")
        if self.plan.mask:
            self.remaining[len(self.plan.dictionaries) + 1] = None

    def begin(self, index):
        """开始实际领取的工作；前一来源已全部迭代完成，才从账本移除。"""
        self.remaining = {key: value for key, value in self.remaining.items() if key >= index}
        self.index = index
        self.current_key = self.keys.get(index)
        self.current_eta, self.detail = "", ""
        self.rate, self.total, self.current = 0.0, 0, 0
        self.sample = None
        self.computing = False
        self.paused = False
        self.last_payload = {}

    def progress(self, payload):
        """合并引擎片段；准备与暂停不进入吞吐采样，单字典进度保持原样。"""
        if "paused" in payload:
            self.paused = bool(payload["paused"])
            self.sample = None
            self.callback(payload)
            return
        if payload.get("cache_directory") or payload.get("pause_error"):
            self.callback(payload)
            return
        if self.paused:
            return
        phase = payload.get("phase_id", "")
        if phase:
            computing = phase.endswith(":compute")
            if not computing or not self.computing:
                self.sample = None
            self.computing = computing
        if not self.computing:
            self.current_eta = ""
        else:
            if payload.get("eta"):
                self.current_eta = payload["eta"]
            if payload.get("total", 0) > 0 and "current" in payload:
                now = time.monotonic()
                self.total, self.current = payload["total"], payload["current"]
                if self.sample is not None:
                    previous_time, previous_count = self.sample
                    if now > previous_time and self.current > previous_count:
                        self.rate = (self.current - previous_count) / (now - previous_time)
                self.sample = (now, self.current)
                if payload.get("eta_rate", 0) > 0:
                    self.rate = payload["eta_rate"]
                if self.rate > 0:
                    self.current_eta = format_duration(max(0, self.total - self.current) / self.rate)
        self.detail = payload.get("detail", self.detail)
        self.last_payload.update(payload)
        self.callback(dict(payload, **self.estimate()))

    def estimate(self):
        """有任何未知后续工作时只展示已知部分，不冒充当前目标总 ETA。"""
        future = [value for index, value in self.remaining.items() if index > self.index]
        # 压缩来源在迭代器越过它之前，仍可能有尚未领取的成员。
        archive = (0 < self.index <= len(self.plan.dictionaries)
                   and Path(self.plan.dictionaries[self.index - 1]).suffix.lower() in ARCHIVE_SUFFIXES)
        unknown = archive or any(value is None for value in future)
        match = re.fullmatch(r"(?:(\d+)天 )?(\d+):(\d+):(\d+)", self.current_eta)
        seconds = (sum(int(value or 0) * unit for value, unit in zip(match.groups(), (86400, 3600, 60, 1)))
                   if match else None)
        known = sum(value for value in future if value is not None)
        if known and self.rate <= 0:
            unknown = True
        extra = known / self.rate if self.rate > 0 else 0
        eta = "估算中" if unknown or seconds is None else ("约 " if self.approximate and extra else "") + format_duration(seconds + extra)
        detail = self.detail + f"\n当前字典/掩码剩余：{self.current_eta or '估算中'}。"
        if unknown:
            detail += "当前目标仍有未知工作量，完整剩余时间正在估算。"
        elif self.approximate:
            detail += "当前目标全部剩余文本按字节吞吐近似估算，候选长度及有效行比例会影响结果。"
        else:
            detail += "仅统计当前目标的剩余工作，不包含其他信号。"
        if extra:
            detail += f"已知后续部分约 {format_duration(extra)}。"
        return {"eta": eta, "detail": detail}

    def completed(self):
        """正常穷尽后才缓存总工作量；已跳过工作不生成虚构统计。"""
        if self.current_key is not None and self.total > 0 and not self.plan.cpu_only:
            cache = self.plan.eta_stats
            cache[self.current_key] = dict(self.last_payload.get("dictionary_stats", {}), total=self.total)
            while len(cache) > 512:
                del cache[next(iter(cache))]
        if self.current_key is not None:
            self.remaining[self.index] = 0
        self.current_eta = format_duration(0)
        self.callback(dict(self.last_payload, **self.estimate()))

    def finished(self):
        """迭代器自然结束后才能宣布全部工作完成，包括最后的压缩成员。"""
        self.remaining.clear()
        self.callback(dict(self.last_payload, eta=format_duration(0), detail="当前目标的字典与掩码已全部完成。"))
