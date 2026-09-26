"""Bounded GPU batch workspace and durable, per-attempt result receipts."""

import hashlib
import json
import os
import re
import subprocess
from dataclasses import replace
from pathlib import Path
from threading import Event

from modules.platform_services.owned_cache import checked_path, inventory, delete_inventory
from modules.platform_services.process_capture import capture_process
from .atomic_json import AtomicJsonSnapshots
from .hash_records import read_hash_records
from .ssid_candidate import result_password


MAX_BYTES = 32 * 1024 * 1024


def digest_file(path):
    with Path(path).open("rb") as stream:
        data = stream.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise ValueError(f"GPU 批量输入超过 8 MiB：{path}。请拆分信号后重试。")
    return hashlib.sha256(data).hexdigest()


def seal(payload):
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    return {"payload": payload, "sha256": hashlib.sha256(encoded).hexdigest()}


def validate(data):
    payload = data.get("payload")
    if not isinstance(payload, dict) or seal(payload)["sha256"] != data.get("sha256"):
        raise ValueError("GPU 批量状态完整性校验失败，原文件已保留。请检查状态文件或恢复有效备份。")
    return data


def snapshot(path):
    return AtomicJsonSnapshots(path, validate, label="GPU batch", max_bytes=MAX_BYTES)


def receipt_for(plan, target_id):
    saved = snapshot(plan.session_dir / "gpu-result.json").load()
    if saved is None:
        return None
    data = saved["payload"]
    if (data["session"] != plan.session_name or data["target_id"] != target_id
            or data["input_digest"] != digest_file(plan.hash_file)):
        return None
    raw = bytes.fromhex(data["password_hex"])
    if not 8 <= len(raw) <= 64:
        raise ValueError("GPU 批量结果凭据无效。原文件已保留，请检查会话文件。")
    password = result_password(raw)
    return {"cracked": True, "password": password,
            "password_encoded": password.encode("utf-8") != raw,
            "found_dictionary": data["found_dictionary"], "error": ""}


class NameBatchCompletion:
    """每个尝试只保留最新名称集合的完成凭据，避免名称变化无限新增记录。"""

    def __init__(self, plan, candidates, message):
        self.store = snapshot(plan.session_dir / "gpu-name-completion.json")
        self.message = message
        raw = "\n".join(value.hex() for value in candidates).encode("ascii")
        self.payload = {"session": plan.session_name, "input_digest": digest_file(plan.hash_file),
                        "names_digest": hashlib.sha256(raw).hexdigest()}

    def exists(self):
        saved = self.store.load()
        if self.store.warning:
            self.message(self.store.warning, "warning")
        return saved is not None and saved["payload"] == self.payload

    def commit(self):
        warning = self.store.save(seal(self.payload))
        if warning:
            self.message(warning, "warning")


def parse_results(raw, members):
    """Match the full hash/AP/client/SSID identity, never just SSID or row order."""
    identities = {}
    for member in members:
        for line in member["records"]:
            fields = line.split("*")
            prefix = ":".join(fields[2:5]).lower().encode("ascii") + b":"
            ssid = bytes.fromhex(fields[5])
            for shown in (ssid, b"$HEX[" + ssid.hex().encode("ascii") + b"]"):
                identities.setdefault(prefix + shown, set()).add((member["target_id"], ssid))
    passwords = {}
    for line in raw.splitlines():
        if not line:
            continue
        try:
            identity, encoded = line.rsplit(b"\t", 1)
            matches = identities[identity]
            password = bytes.fromhex(encoded.decode("ascii"))
            if len({ssid for _, ssid in matches}) != 1 or not 8 <= len(password) <= 64:
                raise ValueError()
            for target_id, _ in matches:
                if target_id in passwords and passwords[target_id] != password:
                    raise ValueError()
                passwords[target_id] = password
        except (KeyError, ValueError, UnicodeError) as exc:
            raise ValueError("GPU 批量结果无法准确匹配信号或密码格式无效，未标记完成。请检查 Hashcat 版本及结果文件。") from exc
    return passwords


class BatchSession:
    """One owned workspace; confirmed passwords are fanned out before reuse."""

    def __init__(self, root, exe, message, *, folder=None):
        self.root = Path(root).resolve()
        self.folder = Path(folder) if folder is not None else self.root / "gpu-batch"
        if self.folder.parent != self.root or not re.fullmatch(r"gpu-batch(?:-[a-f0-9]{32})?", self.folder.name):
            raise ValueError("Invalid GPU batch workspace ownership")
        self.exe, self.message = str(exe), message
        self.data = None
        self.results = {}
        self.output_size = -1
        self.queried = False
        self._continuous = None

    @property
    def continuous(self):
        # 单进程多字典已回退：不再创建或复用连续工作区，旧多字典
        # 工作区视为不兼容，由调用方申请独立批次，原文件保留。
        return None

    def recover(self, cancel=None):
        if not self.folder.exists():
            return
        checked_path(self.root, self.folder)
        store = snapshot(self.folder / "manifest.json")
        saved = store.load()
        if store.warning:
            self.message(store.warning, "warning")
        if saved is None:
            # No manifest means no engine could have started. Still only remove known files.
            return
        self.data = saved["payload"]
        self._validate_members()
        self._ensure_input()
        self.collect_output()
        if (self.folder / "hashcat.potfile").exists():
            self.query(cancel if cancel is not None else Event())
        if self.continuous is not None:
            self.continuous.replay()

    def _validate_members(self):
        members = self.data["members"]
        if not isinstance(members, list) or not 1 <= len(members) <= 128:
            raise ValueError("Invalid GPU batch member list")
        for member in members:
            identity = hashlib.sha256(str(Path(member["hash_file"]).resolve()).encode("utf-8")).hexdigest()[:20]
            if not re.fullmatch(r"wb-" + identity + r"(?:-[1-9][0-9]*)?", member["session"]):
                raise ValueError("Invalid GPU batch session ownership")
            if not member["records"]:
                raise ValueError("Empty GPU batch member")

    def _ensure_input(self):
        lines = dict.fromkeys(line for member in self.data["members"] for line in member["records"])
        raw = ("\n".join(lines) + "\n").encode("ascii")
        self._ensure_file("targets.22000", raw)
        names = self.data.get("name_candidates", ())
        if names:
            if not isinstance(names, list) or any(not re.fullmatch(r"(?:[0-9a-f]{2}){8,32}", name) for name in names):
                raise ValueError("Invalid GPU batch name candidates")
            self._ensure_file("signal-names.txt", "".join(f"$HEX[{name}]\n" for name in names).encode("ascii"))
        if self.continuous is not None:
            self.continuous.ensure_rule()

    def _ensure_file(self, name, raw):
        path = self.folder / name
        if path.exists():
            checked_path(self.root, path)
            if path.stat().st_size > MAX_BYTES or path.read_bytes() != raw:
                raise ValueError("GPU batch input changed; workspace retained")
            return
        temporary = path.with_suffix(".tmp")
        if temporary.exists() or temporary.is_symlink():
            checked_path(self.root, temporary)
        with temporary.open("wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)

    def _clear(self):
        if not self.folder.exists():
            return
        entries = inventory(self.root, self.folder)
        allowed = re.compile(r"(?:(?:manifest|finished|dictionary-boundaries)(?:\.recovery)?\.json|targets\.(?:22000|tmp)|signal-names\.(?:txt|tmp)|hashcat\.potfile|results\.txt|identity\.(?:rule|tmp)|dictionary-hits\.log|"
                             r"dictionary-[a-f0-9]{64}\.(?:exhausted|tmp)|batch-[a-f0-9]{16}\.(?:restore(?:\.new)?|exhausted|tmp)|"
                             r"(?:manifest|finished|dictionary-boundaries)(?:\.recovery)?\.json\.[a-f0-9]{32}\.tmp)")
        if any(path != self.folder and (path.parent != self.folder or not allowed.fullmatch(path.name))
               for path, _ in entries):
            raise ValueError(f"GPU 批量目录含未登记文件，已保留，未清理：{self.folder}。请核对文件归属。")
        delete_inventory(self.root, entries)

    def has_checkpoint(self):
        if not self.folder.exists():
            return False
        saved = snapshot(self.folder / "finished.json").load()
        if saved is not None and saved["payload"] == {"manifest": seal(self.data)["sha256"]}:
            return False
        return any(re.fullmatch(r"batch-[a-f0-9]{16}\.restore(?:\.new)?", p.name)
                   for p in self.folder.iterdir())

    def mark_complete(self):
        warning = snapshot(self.folder / "finished.json").save(seal({"manifest": seal(self.data)["sha256"]}))
        if warning:
            self.message(warning, "warning")

    def discard_unstarted(self):
        """Only after a fresh process failed before computation or restore."""
        if any(self.folder.glob("batch-*.restore*")):
            raise ValueError(f"GPU 批次已有恢复文件，已保留且停止清理：{self.folder}。请检查执行状态后重试。")
        self._clear()
        self.data, self.results, self.output_size, self.queried = None, {}, -1, False
        self._continuous = None

    def compatible(self, targets_and_plans, source, name_candidates=()):
        """Frozen members may include already solved targets, never newly added ones."""
        from .dictionary_availability import path_key
        if self.data is None or not targets_and_plans:
            return False
        names = [value.hex() for value in name_candidates]
        if names != self.data.get("name_candidates", []):
            return False
        sources = tuple(source) if isinstance(source, (tuple, list)) else (source,)
        saved_sources = self.data.get("sources", (self.data["source"],))
        if not names and tuple(map(path_key, sources)) != tuple(map(path_key, saved_sources)):
            return False
        members = {member["target_id"]: member for member in self.data["members"]}
        requested = {target.target_id for target, _ in targets_and_plans}
        if not requested <= members.keys() or members.keys() - requested - self.results.keys():
            return False
        return all(member["session"] == plan.session_name
                   and member["hash_file"] == str(Path(plan.hash_file).resolve())
                   and member["input_digest"] == digest_file(plan.hash_file)
                   for target, plan in targets_and_plans for member in (members[target.target_id],))

    def prepare(self, targets_and_plans, source, *, name_candidates=()):
        reuse = self.compatible(targets_and_plans, source, name_candidates)
        sources = tuple(str(p) for p in source) if isinstance(source, (tuple, list)) else (str(source),)
        source = sources[0]
        if name_candidates:
            source = self.folder / "signal-names.txt"
        members = []
        input_bytes = 0
        for target, plan in targets_and_plans:
            before = digest_file(plan.hash_file)
            records = [line for line, _, _ in read_hash_records(Path(plan.hash_file))]
            input_bytes += sum(len(line) + 1 for line in records)
            if input_bytes > MAX_BYTES // 4:
                raise ValueError("GPU 批次输入超过内存安全上限。请减少本次选择的信号数量。")
            if before != digest_file(plan.hash_file):
                raise ValueError("GPU 批量输入在准备期间发生变化。请停止修改输入文件后重试。")
            members.append({"target_id": target.target_id, "hash_file": str(Path(plan.hash_file).resolve()),
                            "session": plan.session_name, "input_digest": before, "records": records})
        data = {"members": sorted(members, key=lambda m: m["target_id"]), "source": str(source)}
        if len(sources) > 1:
            raise ValueError("单进程多字典已回退，当前仅支持逐字典批量。")
        if name_candidates:
            data["name_candidates"] = [value.hex() for value in name_candidates]
        if reuse:
            data = self.data
            source = data["source"]
        if len(json.dumps(data)) > MAX_BYTES // 2:
            raise ValueError("GPU 批次元数据超过内存安全上限。请减少本次选择的信号数量。")
        if self.data != data:
            if self.has_checkpoint():
                raise ValueError("未完成 GPU 批次的恢复文件已保留，不能改写成员或字典；请使用独立批次。")
            # The previous run's query/receipts must succeed before any checkpoint is discarded.
            if self.data is not None:
                self.collect_output()
                if not self.queried and (self.folder / "hashcat.potfile").exists():
                    self.query(Event())
            self._clear()
            self.folder.mkdir(parents=True)
            checked_path(self.root, self.folder)
            warning = snapshot(self.folder / "manifest.json").save(seal(data))
            if warning:
                self.message(warning, "warning")
            self.data, self.results, self.output_size = data, {}, -1
            self._continuous = None
            self.queried = False
        self._ensure_input()
        base = targets_and_plans[0][1]
        return replace(base, hash_file=str(self.folder / "targets.22000"), session_dir=self.folder,
                       session_name="batch", potfile=self.folder / "hashcat.potfile", ssid_candidate=b"",
                       dictionaries=tuple(data.get("sources", (str(source),))), mask="",
                       selected_job=0 if data.get("sources") else 1,
                       continuous_dictionaries=bool(data.get("sources")), completion_callback=None,
                       eta_stats={}, eta_scope="当前 GPU 批次的当前字典")

    def verify_inputs(self, active_ids=None):
        for member in self.data["members"]:
            if active_ids is not None and member["target_id"] not in active_ids:
                continue
            if digest_file(member["hash_file"]) != member["input_digest"]:
                raise ValueError("原始信号输入在 GPU 批量运行期间发生变化，未标记完成。请重新核对输入。")

    def _save_results(self, found, *, final=False):
        for member in self.data["members"]:
            identity = member["target_id"]
            if identity not in found or self.results.get(identity) == found[identity]:
                continue
            path = Path(member["hash_file"])
            # Removed/changed inputs must not be revived by an old workspace.
            if not path.is_file() or digest_file(path) != member["input_digest"]:
                self.results[identity] = found[identity]
                continue
            directory = self.root / ("session-" + member["session"][3:])
            if not directory.exists():
                self.results[identity] = found[identity]
                continue
            checked_path(self.root, directory)
            payload = {key: member[key] for key in ("target_id", "session", "input_digest")}
            label = "信号名称（批量）" if self.data.get("name_candidates") else Path(self.data["source"]).name
            if self.continuous is not None:
                label = self.continuous.result_label(found[identity], final=final)
                if label is None:
                    continue
            payload.update(password_hex=found[identity].hex(), found_dictionary=label)
            warning = snapshot(directory / "gpu-result.json").save(seal(payload))
            if warning:
                self.message(warning, "warning")
            self.results[identity] = found[identity]

    def collect_output(self):
        path = self.folder / "results.txt"
        if not path.exists():
            return self.results
        size = checked_path(self.root, path).st_size
        stamp = (size, self.continuous.debug_size()) if self.continuous is not None else size
        if stamp == self.output_size:
            return self.results
        if size > MAX_BYTES:
            raise ValueError("GPU batch result exceeds size limit")
        raw = path.read_bytes()
        # A writer may still be appending the last line. Never accept a partial password.
        raw = raw[:raw.rfind(b"\n") + 1]
        self._save_results(parse_results(raw, self.data["members"]))
        self.output_size = stamp
        return self.results

    def query(self, cancel):
        result = capture_process(
            [self.exe, "--show", "-m", "22000", "--potfile-path", str(self.folder / "hashcat.potfile"),
             "--outfile-format", "1,3", "--separator", "\t", "--quiet", "--logfile-disable", str(self.folder / "targets.22000")],
            cancel, timeout=10, output_limit=MAX_BYTES, stderr=subprocess.DEVNULL,
            cwd=str(Path(self.exe).parent))
        if result.returncode != 0:
            raise RuntimeError(f"GPU 批量结果查询失败（退出码 {result.returncode}），会话已保留。请检查 Hashcat 与会话文件。")
        self._save_results(parse_results(result.stdout, self.data["members"]), final=True)
        self.queried = True
        return self.results
