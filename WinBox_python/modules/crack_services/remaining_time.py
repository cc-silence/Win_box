"""当前信号的剩余计算账本；只使用元数据及实际计算统计，不预读字典内容。"""

import json
import math
import os
import re
import time
from pathlib import Path

from .dictionary_completion import DictionaryCompletion
from .dictionary_sources import ARCHIVE_SUFFIXES, MAX_METADATA, MAX_ARCHIVE_ENTRIES, safe_member
from .progress_metrics import format_duration, format_duration_hms, parse_speed
from .dictionary_availability import DictionarySourceUnavailable, source_call


class RemainingTime:
    """由单个目标运行器持有；后续未知工作不冒充完整 ETA，统计缓存有界且绑定输入。"""

    def __init__(self, plan, callback, cancel, clock=None):
        self.plan, self.callback, self.cancel = plan, callback, cancel
        self.clock = clock or time.monotonic
        self.pending = {}
        self.keys = {}
        self.active = None
        self.phase = ""
        self.sample = None
        self.paused = False
        self.measured_work = self.measured_seconds = 0.0
        self.rate = 0.0
        self.current_seconds = None
        self.last_payload = {}
        self.total = None
        self.confirmed = False
        self.bytes = {}
        self.byte_sample = None
        self.byte_rate = 0.0
        self.byte_windows = []
        self.reported_rate = 0.0
        self.current_count = self.consumed_bytes = None
        self.current_approximate = False

    def prepare(self):
        """只读取普通来源身份及完成标记；压缩来源保留未知占位直到实际提取。"""
        target = Path(self.plan.hash_file)
        stamp = target.stat()
        self.context = (os.path.normcase(str(target.resolve())), stamp.st_size, stamp.st_mtime_ns,
                        self.plan.mode, self.plan.cpu_only, self.plan.device_ids, self.plan.workload, self.plan.use_cuda)
        started = self.clock()
        for index, name in enumerate(self.plan.dictionaries, 1):
            if self.plan.selected_job and index < self.plan.selected_job:
                continue
            if self.cancel.is_set():
                raise InterruptedError()
            if self.clock() - started > 120:
                raise TimeoutError("剩余字典元数据读取超时，请检查存储设备。")
            if Path(name).suffix.lower() in ARCHIVE_SUFFIXES:
                self.pending[(index, None)] = None
            else:
                try:
                    self._register(index, Path(name), (os.path.normcase(str(Path(name).resolve())), ""))
                except DictionarySourceUnavailable as exc:
                    if self.plan.selected_job:
                        self.pending[(index, "")] = None
                    else:
                        self.plan.skip_source(exc)
        if self.plan.mask and (not self.plan.selected_job or self.plan.selected_job <= len(self.plan.dictionaries) + 1):
            self.pending[(len(self.plan.dictionaries) + 1, "mask")] = None

    def _register(self, index, path, provenance):
        identity = (index, provenance[1])
        # 完成事实与文件版本分离，必须先沿用执行器的完成判据。
        if DictionaryCompletion(self.plan, provenance).exists():
            self.pending[identity] = 0
            return
        stamp = source_call(path, path.stat) if not provenance[1] else path.stat()
        source_stamp = source_call(provenance[0], Path(provenance[0]).stat) if provenance[1] else stamp
        key = (self.context, provenance, source_stamp.st_size, source_stamp.st_mtime_ns,
               stamp.st_size, stamp.st_mtime_ns)
        self.keys[identity] = key
        self.bytes[identity] = stamp.st_size
        stats = self.plan.eta_stats.get(key, {})
        count = stats.get("count")
        self.pending[identity] = 0 if stamp.st_size == 0 else count if type(count) is int and count >= 0 else None

    def begin(self, index, provenance=None):
        """领取实际成员，不从显示文本推断成员序号或完成状态。"""
        self.active = (index, provenance[1] if provenance is not None else "mask")
        self.phase, self.sample = "", None
        self.current_seconds, self.total = None, None
        self.last_payload = {}
        self.confirmed = False
        self.paused = False
        self.byte_sample = None
        self.reported_rate = 0.0
        self.current_count = self.consumed_bytes = None
        self.current_approximate = False

    def _inventory(self, directory):
        """读取提取器刚校验或发布的有界清单，不提前解压后续来源。"""
        manifest = Path(directory) / "manifest.json"
        if manifest.stat().st_size > MAX_METADATA:
            raise ValueError("字典缓存清单过大，请检查缓存目录。")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        source = os.path.normcase(str(Path(data["source"][0]).resolve()))
        index = next(i for i, name in enumerate(self.plan.dictionaries, 1)
                     if os.path.normcase(str(Path(name).resolve())) == source)
        records = data["files"]
        if not records or len(records) > MAX_ARCHIVE_ENTRIES:
            raise ValueError("字典缓存成员清单无效，请重新准备。")
        for record in records:
            if self.cancel.is_set():
                raise InterruptedError()
            member = safe_member(record[0])
            self._register(index, Path(directory) / member, (source, os.path.normcase(member)))
        self.pending.pop((index, None), None)

    def progress(self, payload):
        """将分片进度附加目标 ETA；暂停、准备和无计数片段不产生吞吐样本。"""
        if payload.get("event") == "backend_changed":
            self.sample = self.byte_sample = None
            self.measured_work = self.measured_seconds = self.rate = self.byte_rate = 0.0
            self.byte_windows.clear()
            self.keys.clear()
            self.current_seconds = self.total = None
            self.reported_rate = 0.0
            self.current_count = self.consumed_bytes = None
            self.current_approximate = False
            self.last_payload = {}
        if payload.get("cache_directory"):
            self._inventory(payload["cache_directory"])
            self.callback(payload)
            return
        if "paused" in payload:
            self.paused = bool(payload["paused"])
            self.sample = None
            self.byte_sample = None
            self.callback(payload)
            return
        if payload.get("pause_error"):
            self.callback(payload)
            return
        if self.paused:
            return
        phase = payload.get("phase_id", self.phase)
        if phase != self.phase:
            self.sample = None
            self.byte_sample = None
            self.current_seconds = None
            self.phase = phase
            self.reported_rate = 0.0
            self.current_count = self.consumed_bytes = None
            self.current_approximate = False
        computing = phase == "compute" or phase.endswith(":compute")
        if computing:
            eta = payload.get("eta", "")
            match = re.fullmatch(r"(?:(\d+)天 )?(\d+):(\d+):(\d+)", eta)
            if match:
                self.current_seconds = sum(int(v or 0) * u for v, u in zip(match.groups(), (86400, 3600, 60, 1)))
                self.current_approximate = False
            cpu = self.plan.cpu_only
            parsed = parse_speed(payload.get("speed", ""))
            if not cpu and parsed and parsed[1] == "H/s":
                self.reported_rate = parsed[0]
            count = payload.get("checked") if cpu else payload.get("current")
            total = payload.get("candidate_total") if cpu else payload.get("total")
            if not cpu and "total" in payload and (type(total) is not int or total <= 0):
                count = None
                self.current_seconds = None
                self.sample = None
                self.total = None
                self.current_count = self.consumed_bytes = None
            if type(total) is int and (total >= 0 if cpu else total > 0):
                self.total = total
            if type(count) is int and count >= 0:
                self.current_count = count
                now = self.clock()
                if self.sample is not None:
                    old_time, old_count = self.sample
                    if now > old_time and count >= old_count:
                        self.measured_seconds += now - old_time
                        self.measured_work += count - old_count
                    elif count < old_count:
                        self.rate = 0.0
                self.sample = (now, count)
                if self.measured_seconds > 0:
                    self.rate = self.measured_work / self.measured_seconds
                if not cpu and self.total is not None and self.rate > 0:
                    self.current_seconds = max(0, self.total - count) / self.rate
                    self.current_approximate = False
            current, total_bytes = payload.get("current"), payload.get("total")
            size = self.bytes.get(self.active)
            if (size is not None and type(current) is int and type(total_bytes) is int
                    and total_bytes > 0 and 0 <= current <= total_bytes):
                consumed = current if cpu else size * current / total_bytes
                self.consumed_bytes = consumed
                now = self.clock()
                if self.byte_sample is not None:
                    old_time, old_bytes = self.byte_sample
                    if now > old_time and consumed >= old_bytes:
                        self.byte_windows.append((now - old_time, consumed - old_bytes))
                        self.byte_windows = self.byte_windows[-15:]
                        elapsed = sum(t for t, _b in self.byte_windows)
                        self.byte_rate = sum(b for _t, b in self.byte_windows) / elapsed
                    elif consumed < old_bytes:
                        self.byte_windows.clear()
                        self.byte_rate = 0.0
                self.byte_sample = (now, consumed)
                if cpu and payload.get("eta_rate", 0) > 0:
                    self.byte_rate = payload["eta_rate"]
                elif self.byte_rate <= 0 and self.current_seconds and size > consumed:
                    self.byte_rate = (size - consumed) / self.current_seconds
            # 引擎计数、速度和 ETA 可能分片到达；只合并当前阶段已知量，不制造新采样。
            if (not cpu and not match and self.rate <= 0 and self.reported_rate > 0
                    and (self.current_seconds is None or self.current_approximate or type(count) is int)
                    and self.total is not None and self.current_count is not None):
                self.current_seconds = max(0, self.total - self.current_count) / self.reported_rate
                self.current_approximate = True
            if (not self.byte_windows and self.current_seconds and self.current_seconds > 0
                    and size is not None and self.consumed_bytes is not None and size > self.consumed_bytes):
                self.byte_rate = (size - self.consumed_bytes) / self.current_seconds
        else:
            self.sample = None
            self.byte_sample = None
            self.current_seconds = None
        self.last_payload.update(payload)
        self.callback(dict(payload, **self.estimate()))

    def estimate(self):
        """返回独立目标字段；已知部分只在 tooltip 中呈现，零只用于确认完成。"""
        from .dictionary_availability import path_key
        future_items = [(identity, count) for identity, count in self.pending.items()
                        if identity != self.active and not (identity[0] <= len(self.plan.dictionaries)
                        and path_key(self.plan.dictionaries[identity[0] - 1]) in self.plan.skipped_sources)]
        approximate = self.current_approximate
        unknown = False
        extra = 0.0
        mask_unknown = False
        for identity, count in future_items:
            if count == 0:
                continue
            if count is not None and (self.rate > 0 or self.reported_rate > 0):
                extra += count / (self.rate or self.reported_rate)
                approximate |= self.rate <= 0
            elif identity in self.bytes and self.byte_rate > 0:
                extra += self.bytes[identity] / self.byte_rate
                approximate = True
            else:
                unknown = True
                mask_unknown |= identity[1] == "mask"
        seconds = self.current_seconds
        valid = seconds is not None and math.isfinite(seconds)
        ready = valid and not unknown and (seconds + extra > 0 or self.confirmed)
        detail = str(self.last_payload.get("detail", ""))
        detail += f"\n预计剩余计算时间：{self.plan.eta_scope}的剩余字典及掩码，不包含其他信号；解压、缓存构建和设备初始化时间未计入。"
        detail += f"\n当前字典/掩码剩余：{format_duration_hms(seconds) if valid else '估算中'}。"
        if self.plan.cpu_only:
            detail += "当前字典按实测字节吞吐近似估计。"
        if approximate:
            detail += "后续文本按文件字节数和当前信号实测吞吐近似估计；候选长度、有效行比例及多记录计算会影响误差。"
        if unknown:
            detail += "仍有未知工作量或尚无有效采样，完整剩余时间估算中。"
        if extra:
            detail += f"已知后续部分预计 {format_duration_hms(extra)}。"
        eta = ("约 " if approximate else "") + format_duration(seconds + extra) if ready else "估算中"
        if valid and mask_unknown and all(count is not None or identity in self.bytes or identity[1] == "mask"
                                         for identity, count in future_items) and self.byte_rate > 0:
            eta = "约 " + format_duration(seconds + extra) + "（掩码待估）"
        return {"target_eta": eta, "detail": detail}

    def completed(self):
        """确认正常穷尽或跳过后移除工作；只有实际取得的总量才写入缓存。"""
        if self.cancel.is_set():
            raise InterruptedError()
        key = self.keys.get(self.active)
        if key is not None and self.total is not None:
            self.plan.eta_stats[key] = dict(self.last_payload.get("dictionary_stats", {}), count=self.total)
            while len(self.plan.eta_stats) > 512:
                del self.plan.eta_stats[next(iter(self.plan.eta_stats))]
        self.pending.pop(self.active, None)
        if self.plan.completion_callback is not None:
            self.plan.completion_callback()
        self.current_seconds = 0
        self.confirmed = True
        self.sample = None
        self.callback(dict(self.last_payload, **self.estimate(), event="eta"))

    def finished(self):
        """仅在迭代自然结束且未取消时发出目标计算完成。"""
        if self.cancel.is_set():
            raise InterruptedError()
        self.pending.clear()
        self.current_seconds = 0
        self.confirmed = True
        self.callback(dict(self.last_payload, **self.estimate(), event="eta"))
