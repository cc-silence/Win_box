"""本机 CPU 字典后端：OpenSSL PBKDF2，无 OpenCL、外部程序或网络依赖。"""

import hashlib
import hmac
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Condition, Event

from modules.platform_services.cpu_compute_priority import prepare_cpu_worker

from .hash_records import read_hash_records
from .progress_metrics import format_duration
from .dictionary_completion import DictionaryCompletion
from .dictionary_availability import DictionarySourceUnavailable, source_call
from .atomic_json import AtomicJsonSnapshots
from .cpu_checkpoint import CpuCheckpoint


def worker_count(selected=0):
    """返回实际并行线程数；0 使用可见逻辑处理器，最多 64 个，不设置亲和性。"""
    available = max(1, min(os.cpu_count() or 1, 64))
    return min(available, max(1, int(selected))) if selected else available


class CpuUnsupportedError(ValueError):
    """输入与当前 CPU 后端能力不匹配；重试不能改变结论，调用方应跳过并继续队列。"""


def load_cpu_records(path):
    """验证全部输入后预计算上下文；不支持的记录使整个目标失败，禁止漏检后报穷尽。"""
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("CPU 输入超过 4 MiB，请拆分目标后重新导入。")
    records = []
    identities = set()
    for number, (line, _, _) in enumerate(read_hash_records(path), 1):
        fields = line.split("*")
        digest, ap, sta, ssid = (bytes.fromhex(value) for value in fields[2:6])
        identities.add((ssid, ap))
        if fields[1] == "01":
            records.append((ssid, digest, 0, b"PMK Name" + ap + sta, b""))
            continue
        nonce, eapol = (bytes.fromhex(value) for value in fields[6:8])
        pair = int(fields[8], 16)
        info = int.from_bytes(eapol[5:7], "big")
        version = info & 7
        if pair not in (0, 2):
            raise CpuUnsupportedError(f"CPU 第 {number} 条消息对 0x{pair:02x} 不支持；仅支持 00/02，不执行 nonce 修正。请使用 GPU 或重新导入准确的 M2 组合。")
        if version not in (1, 2):
            raise CpuUnsupportedError(f"CPU 第 {number} 条密钥版本 {version} 不支持；版本 3 需要 SHA256 PTK 派生及 AES-CMAC，本后端未实现，请使用 GPU。")
        if (eapol[4] not in (2, 254) or not info & 8 or not info & 0x100
                or info & (0x40 | 0x80 | 0x200 | 0x400 | 0x800 | 0x1000)
                or not any(nonce) or not any(eapol[17:49])
                or int.from_bytes(eapol[97:99], "big") != len(eapol) - 99):
            raise CpuUnsupportedError(f"CPU 第 {number} 条不是完整的客户端 M2，请从原始包重新导入。")
        snonce = eapol[17:49]
        context = min(ap, sta) + max(ap, sta) + min(nonce, snonce) + max(nonce, snonce)
        records.append((ssid, digest, version, b"Pairwise key expansion\0" + context + b"\0", eapol))
    if len(identities) != 1:
        raise ValueError("CPU 单个目标包含多个网络，请通过导入入口按网络拆分。")
    return tuple(records)


def verify_candidate(password, records):
    """验证一个 8-63 字节候选；同一 SSID 只派生一次 PMK，命中任一准确记录即返回真。"""
    if not 8 <= len(password) <= 63:
        return False
    pmk = hashlib.pbkdf2_hmac("sha1", password, records[0][0], 4096, 32)
    for _, expected, version, context, eapol in records:
        key = hmac.digest(pmk, context, "sha1")
        actual = key[:16] if not version else hmac.digest(key[:16], eapol, "md5" if version == 1 else "sha1")[:16]
        if hmac.compare_digest(actual, expected):
            return True
    return False


def dictionary_candidate(raw, first=False):
    """按字节读取候选；只去行尾，保留空格，支持严格 $HEX[]，不猜测本地编码。"""
    if first:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")):
            raise ValueError("CPU 字典不支持 UTF-16/32，请转换为 UTF-8 文本。")
        raw = raw.removeprefix(b"\xef\xbb\xbf")
    raw = raw.removesuffix(b"\n").removesuffix(b"\r")
    if raw.startswith(b"$HEX["):
        if not re.fullmatch(rb"\$HEX\[(?:[0-9a-fA-F]{2})*\]", raw):
            raise ValueError("CPU 字典包含无效 $HEX[] 行，请修正十六进制编码。")
        raw = bytes.fromhex(raw[5:-1].decode("ascii"))
    return raw if 8 <= len(raw) <= 63 else None


class NativeCpuRunner:
    """在队列后台线程执行字典，线程池只计算固定成本候选；批次完成后原子提交恢复偏移。"""

    SUPPORTS_PAUSE = True
    MAX_SECONDS = 7 * 24 * 3600

    def __init__(self, plan, progress_callback=None, message_callback=None):
        self.plan = plan
        self._progress = progress_callback or (lambda _payload: None)
        self._message = message_callback or (lambda _text, _level: None)
        self._stop_event = Event()
        self._condition = Condition()
        self._pause_requested = False
        self._paused_seconds = 0.0
        self._worked = False
        self.error_scope = "target"
        self.retry_allowed = True

    def close(self):
        """线程池由 run 的上下文退出回收；关闭时释放暂停等待。"""
        self.request_stop()

    def request_stop(self):
        """请求在固定成本的当前候选结束后停止；未提交批次下次重跑，不跳过候选。"""
        self._stop_event.set()
        with self._condition:
            self._condition.notify_all()

    def request_pause(self, paused):
        """请求在已提交批次边界暂停；唤醒由继续或取消直接触发。"""
        with self._condition:
            self._pause_requested = bool(paused)
            self._condition.notify_all()
        return True

    def _checkpoint(self, before_wait=None):
        """只有队列线程等待，计算线程完成当前批次后才确认暂停。"""
        with self._condition:
            if self._pause_requested and not self._stop_event.is_set():
                if before_wait is not None:
                    before_wait()
                started = time.monotonic()
                self._progress({"paused": True, "active_at": started})
                self._condition.wait_for(lambda: not self._pause_requested or self._stop_event.is_set())
                now = time.monotonic()
                self._paused_seconds += now - started
                if not self._stop_event.is_set():
                    self._progress({"paused": False, "active_at": now})
        self._check()

    def _check(self):
        if self._stop_event.is_set():
            raise InterruptedError()
        if time.monotonic() - self._started - self._paused_seconds >= self.MAX_SECONDS:
            raise TimeoutError("CPU 任务达到七天时限；已提交检查点保留，可重新开始续跑。")

    def run(self):
        """返回与 GPU 相同的终局字段，失败和取消绝不标记 exhausted。"""
        self._started = time.monotonic()
        original_progress = self._progress
        try:
            self._check()
            if self.plan.mode != "22000" or (self.plan.mask and self.plan.selected_job != -1):
                raise ValueError("CPU 后端仅支持归一化 22000 字典任务，不支持掩码或旧 2500 输入；请清空掩码、重新导入或使用 GPU。")
            if not self.plan.dictionaries and self.plan.selected_job != -1:
                raise ValueError("CPU 没有可用字典，请启用文本字典。")
            records = load_cpu_records(Path(self.plan.hash_file))
            if self.plan.ssid_candidate and self.plan.selected_job in (-1, 0, 1):
                from .ssid_candidate import result_password
                if self.plan.selected_job == -1:
                    self._progress({"title": "正在尝试信号名称", "phase_id": "ssid:compute",
                                    "current": 0, "total": 1, "indeterminate": False})
                self._check()
                matched = verify_candidate(self.plan.ssid_candidate, records)
                self._worked = True
                self._check()
                password = result_password(self.plan.ssid_candidate) if matched else ""
                if matched or self.plan.selected_job == -1:
                    return {"cracked": matched, "exhausted": not matched, "error": "",
                            "password": password,
                            "password_encoded": matched and password.encode("utf-8") != self.plan.ssid_candidate,
                            "found_dictionary": "信号名称", "worked": True}
            self.error_scope = "job"
            from .remaining_time import RemainingTime
            ledger = RemainingTime(self.plan, self._progress, self._stop_event)
            ledger.prepare()
            self._progress = ledger.progress
            workers = worker_count(self.plan.cpu_threads)
            from modules.platform_services.windows_compute_host import cpu_model_name
            self._cpu_name = cpu_model_name() or "CPU（型号不可用）"
            self._message(f"本机 CPU / OpenSSL：{workers} 个并行工作线程，无需 OpenCL。适合小字典，速度不能与 GPU 相比；不支持掩码、nonce 修正及密钥版本 3。", "info")
            # OpenSSL 的 PBKDF2 释放 GIL；有界线程池可并行且不需要冻结程序派生子进程。
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="WinBoxCPU") as pool:
                for _, name, index, job, provenance in self.plan.iter_jobs(self._stop_event, self._progress):
                    ledger.begin(index, provenance)
                    self._check()
                    completion = DictionaryCompletion(self.plan, provenance)
                    if completion.exists():
                        self._message(f"已跳过当前目标已跑完的{job}", "info")
                        ledger.completed()
                        if self.plan.selected_job:
                            return {"exhausted": True, "skipped": True, "error": ""}
                        continue
                    self._job_text = job
                    try:
                        result = self._dictionary(Path(name), records, pool, workers, index)
                    except DictionarySourceUnavailable as exc:
                        if self.plan.selected_job:
                            raise
                        self.plan.skip_source(exc)
                        continue
                    if result is not None:
                        if result.get("cracked"):
                            result["found_dictionary"] = self.plan.dictionary_name("dict", name, index)
                        return result
                    self._check()
                    self.retry_allowed = False
                    completion.commit()
                    self.retry_allowed = True
                    ledger.completed()
            self._check()
            if not self.plan.skipped_sources:
                ledger.finished()
            return {"cracked": False, "exhausted": not self.plan.skipped_sources,
                    "incomplete": bool(self.plan.skipped_sources), "error": ""}
        except InterruptedError:
            return {"cracked": False, "cancelled": True, "exhausted": False, "worked": self._worked, "error": ""}
        except Exception as exc:
            if self._stop_event.is_set() and self.retry_allowed:
                return {"cracked": False, "cancelled": True, "exhausted": False, "worked": self._worked, "error": ""}
            unsupported = isinstance(exc, CpuUnsupportedError)
            return {"cracked": False, "exhausted": False, "error": f"CPU 后端失败：{exc}",
                    "error_scope": self.error_scope, "retry_allowed": self.retry_allowed and not unsupported,
                    "unsupported_cpu": unsupported}
        finally:
            self._progress = original_progress

    def _dictionary(self, path, records, pool, workers, index):
        """按有界批次读字典；身份绑定输入内容、字典路径/大小/时间，恢复不依赖核心数。"""
        original = Path(self.plan.dictionaries[index - 1])
        def source_call(name, operation, *args):
            # 提取后的缓存属于工作空间，其读取失败仍须停止队列。
            from .dictionary_availability import source_call as read_source
            return read_source(name, operation, *args) if path == original else operation(*args)
        self._check()
        stamp = source_call(path, path.stat)
        identity = ("native-cpu-1", records, str(path.resolve()), stamp.st_size, stamp.st_mtime_ns)
        key = hashlib.sha256(repr(identity).encode("utf-8")).hexdigest()
        checkpoint = self.plan.session_dir / f"cpu-{key}.json"
        offset = checked = skipped = 0

        def validate_checkpoint(saved):
            """主、备用检查点共用输入身份与偏移验证，不接受未提交批次。"""
            if (not isinstance(saved, dict) or saved.get("key") != key
                    or any(type(saved.get(k)) is not int or saved[k] < 0 for k in ("offset", "checked", "skipped"))
                    or saved["offset"] > stamp.st_size):
                raise ValueError("CPU 检查点无效，请移开损坏的会话文件后重试。")
            return saved

        snapshots = AtomicJsonSnapshots(checkpoint, validate_checkpoint, label="CPU 检查点", max_bytes=4096)
        saved = snapshots.load()
        if saved is not None:
            offset, checked, skipped = (saved[k] for k in ("offset", "checked", "skipped"))
        checkpoint_warning = snapshots.warning
        checkpoint_warnings = {checkpoint_warning} if checkpoint_warning else set()
        if checkpoint_warning:
            self._message(checkpoint_warning, "warning")
        def save_checkpoint(data):
            self.retry_allowed = False
            warning = snapshots.save(data)
            if warning and warning not in checkpoint_warnings:
                self._message(warning, "warning")
                checkpoint_warnings.add(warning)
            self.retry_allowed = True

        checkpoint_writer = CpuCheckpoint(save_checkpoint)
        title = f"CPU 字典：{path.name}"
        job = self._job_text
        self._message(f"当前{job}，从字节 {offset} 开始。", "info")
        started = time.monotonic() - self._paused_seconds
        base_checked = checked
        base_offset = offset
        last_sample = (started, checked)
        last_emit = 0.0
        guess = ""

        def report():
            nonlocal last_sample
            now = time.monotonic() - self._paused_seconds
            elapsed = max(now - started, 0.001)
            speed = (checked - base_checked) / elapsed
            sample_time, sample_checked = last_sample
            current_speed = (checked - sample_checked) / max(now - sample_time, 0.001)
            last_sample = (now, checked)
            byte_speed = (offset - base_offset) / elapsed
            self._progress({"title": title, "current": offset, "total": stamp.st_size,
                "phase_id": key + ":compute", "counter_unit": "bytes", "speed_unit": "candidates/s",
                "speed": f"{current_speed:.1f} candidates/s" if checked > sample_checked else "", "average_speed": speed,
                "guess": guess, "worked": self._worked,
                "eta": format_duration((stamp.st_size - offset) / byte_speed) if byte_speed > 0 else "",
                "eta_rate": byte_speed,
                "checked": checked,
                "candidate_total": checked if offset == stamp.st_size else None,
                "job_text": job, "job_index": index, "job_total": len(self.plan.dictionaries),
                "hw": self._cpu_name, "workers": str(workers), "indeterminate": False,
                "detail": f"按字节进度；已验证 {checked} 行，跳过长度不符 {skipped} 行。剩余时间按本次字节吞吐估算，候选长度和有效行比例变化会影响估计。密码长度按 8-63 字节计算，原始 PMK 不作为口令。"})

        def verify(password):
            prepare_cpu_worker()
            self._check()
            matched = verify_candidate(password, records)
            self._worked = True
            return matched

        report()
        try:
            with source_call(path, path.open, "rb") as stream:
                if offset and offset != stamp.st_size:
                    source_call(path, stream.seek, offset - 1)
                    if source_call(path, stream.read, 1) != b"\n":
                        raise ValueError("CPU 检查点不在字典行边界，请移开损坏的会话文件。")
                source_call(path, stream.seek, offset)
                while True:
                    self._checkpoint(checkpoint_writer.flush)
                    candidates = []
                    invalid = 0
                    for _ in range(workers * 4):
                        self._check()
                        position = source_call(path, stream.tell)
                        raw = source_call(path, stream.readline, 1024 * 1024 + 1)
                        if not raw:
                            break
                        if len(raw) > 1024 * 1024:
                            raise ValueError("CPU 字典单行超过 1 MiB，请检查字典格式。")
                        candidate = dictionary_candidate(raw, first=position == 0)
                        if candidate is None:
                            invalid += 1
                        else:
                            candidates.append(candidate)
                    end = source_call(path, stream.tell)
                    if end == offset:
                        break
                    matches = list(pool.map(verify, candidates))
                    if candidates:
                        guess = candidates[-1].decode("utf-8", errors="replace")
                    if (source_call(path, path.stat).st_size, source_call(path, path.stat).st_mtime_ns) != (stamp.st_size, stamp.st_mtime_ns):
                        raise ValueError("CPU 字典运行期间发生变化，请重新开始。")
                    for candidate, matched in zip(candidates, matches):
                        if matched:
                            self._check()
                            try:
                                password = candidate.decode("utf-8")
                            except UnicodeDecodeError:
                                password = ""
                            if not password or any(ord(c) < 32 or ord(c) == 127 for c in password) or password.startswith("$HEX["):
                                password = "$HEX[" + candidate.hex() + "]"
                                self._message("命中口令包含非 UTF-8 字节或控制字符，结果使用 $HEX[] 无损表示。", "info")
                            checked += len(candidates)
                            skipped += invalid
                            offset = end
                            report()
                            self._check()
                            return {"cracked": True, "password": password, "exhausted": False, "error": "",
                                    "password_encoded": password.encode("utf-8") != candidate}
                    checked += len(candidates)
                    skipped += invalid
                    offset = end
                    now = time.monotonic()
                    # 只提交全部验证完且未命中的批次；取消不能丢掉已计算的偏移。
                    checkpoint_writer.update({"key": key, "offset": offset, "checked": checked, "skipped": skipped})
                    self._check()
                    if now - last_emit >= 0.5 or offset == stamp.st_size:
                        report()
                        last_emit = now
        finally:
            checkpoint_writer.flush()
        report()
        self._check()
        if (source_call(path, path.stat).st_size, source_call(path, path.stat).st_mtime_ns) != (stamp.st_size, stamp.st_mtime_ns):
            raise ValueError("CPU 字典运行期间发生变化，请重新开始。")
        return None


def benchmark_cpu(selected, cancel, seconds=2.0):
    """使用同一 PMKID 校验内核测量有界 CPU 吞吐，返回现有基准结果协议。"""
    if cancel.is_set():
        raise InterruptedError("CPU 基准已取消。")
    if not 0 < seconds <= 30:
        raise ValueError("CPU 基准时长必须在 0-30 秒内。")
    # IEEE WPA 已知答案，避免仅运行计算就宣称密码学自检成功。
    expected = bytes.fromhex("f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e")
    if not hmac.compare_digest(hashlib.pbkdf2_hmac("sha1", b"password", b"IEEE", 4096, 32), expected):
        raise RuntimeError("CPU PBKDF2 已知答案自检失败，请检查 Python/OpenSSL 环境。")
    workers = worker_count(selected)
    records = ((b"WinBox benchmark", bytes(16), 0, b"PMK Name" + bytes(12), b""),)
    started = time.monotonic()
    count = 0

    def verify(_):
        prepare_cpu_worker()
        if cancel.is_set():
            raise InterruptedError("CPU 基准已取消。")
        return verify_candidate(b"benchmark-password", records)

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="WinBoxCPUBench") as pool:
        while time.monotonic() - started < seconds:
            list(pool.map(verify, range(workers * 4)))
            count += workers * 4
    elapsed = time.monotonic() - started
    if cancel.is_set():
        raise InterruptedError("CPU 基准已取消。")
    return 0, f"Speed.#1: Native CPU / OpenSSL ({workers} workers): {count / max(elapsed, 0.001):.1f} candidates/s; PMKID, {count} candidates, {elapsed:.2f}s"
