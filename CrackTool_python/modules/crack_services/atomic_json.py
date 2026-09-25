"""有界双快照：共享原子提交、版本选取和文件占用降级，不修改文件权限。"""

import json
import logging
import os
import stat
import time
from pathlib import Path
from threading import RLock
from uuid import uuid4
from weakref import WeakValueDictionary


class _PathGuard:
    """相同路径的存储实例共享锁；最后一个实例释放后自动回收。"""

    def __init__(self):
        self.lock = RLock()


_guards = WeakValueDictionary()
_guards_lock = RLock()


class AtomicJsonSnapshots:
    """保存一份主快照和最多一份备用；调用方负责业务字段校验。"""

    def __init__(self, path, normalize, *, label="状态", max_bytes=None, retain_previous=False):
        self.path = Path(path)
        self.recovery_path = self.path.with_suffix(".recovery.json")
        self.previous_path = self.path.with_suffix(".previous.json") if retain_previous else None
        self.loaded_revision = 0
        self.invalid_paths = ()
        self.normalize, self.label, self.max_bytes = normalize, label, max_bytes
        self.revision = 0
        self.warning = ""
        identity = os.path.normcase(os.path.abspath(self.path))
        with _guards_lock:
            self._guard = _guards.get(identity)
            if self._guard is None:
                self._guard = _PathGuard()
                _guards[identity] = self._guard

    def load(self):
        """仅从完整、有效的已提交文件恢复；无文件返回 None，坏文件不冒充空记录。"""
        with self._guard.lock:
            candidates, errors, invalid = [], [], []
            paths = (self.path, self.recovery_path) + ((self.previous_path,) if self.previous_path else ())
            for path in paths:
                try:
                    if self.max_bytes is None:
                        text = path.read_text(encoding="utf-8")
                    else:
                        with path.open("rb") as stream:
                            raw = stream.read(self.max_bytes + 1)
                        if len(raw) > self.max_bytes:
                            raise ValueError(f"{self.label}文件超过 {self.max_bytes} 字节")
                        text = raw.decode("utf-8")
                    data = json.loads(text)
                    if not isinstance(data, dict):
                        raise ValueError(f"{self.label}格式无效")
                    revision = data.get("revision", 0)
                    if type(revision) is not int or revision < 0:
                        raise ValueError(f"{self.label}版本序号无效")
                    data = self.normalize(data)
                    candidates.append((revision, path, data))
                except FileNotFoundError:
                    continue
                except (OSError, ValueError) as exc:
                    errors.append(f"{path}：{exc}")
                    invalid.append(path)
            self.invalid_paths = tuple(invalid)
            if not candidates:
                if errors:
                    raise ValueError(f"没有可读取的有效{self.label}：" + "；".join(errors))
                return None
            revision, path, data = max(candidates, key=lambda item: item[0])
            self.loaded_revision = revision
            self.revision = max(self.revision, revision)
            self.warning = f"已从备用{self.label}文件恢复有效记录：{path}。" if path != self.path else ""
            if errors:
                self.warning += "部分文件无法读取，已使用有效副本：" + "；".join(errors)
            data.pop("revision", None)
            return data

    def save(self, data):
        """先同步后原子发布；两份都失败才抛错，旧的已提交记录保持完整。"""
        with self._guard.lock:
            previous = None
            if self.previous_path is not None:
                try:
                    old = self.load()
                    if old is not None:
                        previous = dict(old, revision=self.loaded_revision)
                except ValueError:
                    # 无有效旧快照时不能把坏文件轮换成备份；调用方负责显式恢复。
                    previous = None
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = dict(data, revision=max(time.time_ns(), self.revision + 1))
            try:
                self._atomic_write(self.path, data)
            except OSError as primary_error:
                try:
                    self._atomic_write(self.recovery_path, data)
                except OSError as recovery_error:
                    raise OSError(f"主、备用{self.label}均无法保存。主文件：{primary_error}；"
                                  f"备用文件：{recovery_error}") from recovery_error
                cause = primary_error
                while isinstance(cause.__cause__, OSError):
                    cause = cause.__cause__
                code = getattr(cause, "winerror", None) or cause.errno
                reason = cause.strerror or str(cause)
                detail = f"[错误码 {code}] {reason}" if code is not None else reason
                warning = (f"主{self.label}文件暂时无法保存，原因：{detail}。"
                           f"已安全保存到备用文件：{self.recovery_path}。任务可继续，重启会自动恢复。")
                if self.warning != warning:
                    logging.getLogger(__name__).warning("Primary snapshot failed; recovery committed: %s", primary_error)
            else:
                warning = ""
                try:
                    self.recovery_path.unlink(missing_ok=True)
                except OSError as exc:
                    warning = f"主{self.label}已保存，旧备用文件暂时无法清理：{self.recovery_path}；{exc}。不影响恢复最新记录。"
            if self.previous_path is not None:
                try:
                    self._atomic_write(self.previous_path, previous if previous is not None else data)
                except OSError as exc:
                    warning += f"最新{self.label}已保存，但旧快照备份未更新：{exc}。"
            self.revision = data["revision"]
            self.warning = warning
            return warning

    @staticmethod
    def _atomic_write(path, data):
        """唯一临时文件写入并同步后替换；失败不删旧快照、不改变只读属性。"""
        temporary = path.with_name(path.name + f".{uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            try:
                temporary.replace(path)
            except PermissionError as exc:
                try:
                    readonly = bool(getattr(path.stat(), "st_file_attributes", 0)
                                    & stat.FILE_ATTRIBUTE_READONLY)
                except OSError:
                    readonly = False
                hint = ("目标文件具有只读属性，请核实来源并手动解除只读后重试。" if readonly else
                        "无法仅凭此错误确定权限原因；请检查文件占用、替换/删除权限和安全软件拦截记录。")
                raise PermissionError(f"状态文件原子替换失败：{path}；{exc}。{hint}") from exc
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as exc:
                logging.getLogger(__name__).warning("Snapshot temporary cleanup failed: %s: %s", temporary, exc)
