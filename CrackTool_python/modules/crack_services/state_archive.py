"""Immutable per-record recovery transactions and a cold membership catalog.

This supplements the live JSON slots. Objects are durable before the commit
manifest is published. Normal progress never rewrites the membership catalog.
Checksums detect syntactically valid corruption as well as truncated writes.
"""
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from uuid import uuid4

from modules.platform_services.owned_cache import checked_path


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class StateArchive:
    KEEP_COMMITS = 8
    KEEP_CATALOGS = 4
    MAX_BYTES = 64 * 1024 * 1024
    NAME = re.compile(r"(commit|catalog)-([0-9]{20})-([a-f0-9]{64})[.]json")
    OBJECT = re.compile(r"([a-f0-9]{64})-([a-f0-9]{32})[.]json")

    def __init__(self, state_path, normalize):
        self.root = Path(state_path).with_suffix(".archive")
        self.normalize = normalize
        self.loaded_revision = 0
        self.warning = ""
        self._records = {}
        self._catalog = None
        self._catalog_signature = None

    @staticmethod
    def _membership(data):
        # Attempt changes invalidate old completion evidence, just like removal.
        fields = ("target_id", "group_id", "hash_file", "source",
                  "ssid", "ssid_hex", "bssid", "attempt")
        return digest(encode({
            "groups": data["groups"], "root_order": data["root_order"],
            "targets": [{key: target.get(key) for key in fields}
                        for target in data["targets"]],
        }))

    def _read(self, path, expected):
        # The root and its ancestors are checked once at the operation boundary.
        # Recheck every relative component, including the leaf, without repeatedly
        # resolving the entire Windows drive path for each immutable object.
        path.relative_to(self.root)
        if ".." in path.parts:
            raise ValueError(f"Unsafe recovery path: {path}")
        current = path
        while current != self.root:
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError(f"Recovery link retained: {current}")
            current = current.parent
        with path.open("rb") as stream:
            # Bound by the opened file, not a 64 MiB allocation per small record.
            size = os.fstat(stream.fileno()).st_size
            if size > self.MAX_BYTES:
                raise ValueError(f"Recovery object exceeds size limit: {path}")
            raw = stream.read(size + 1)
        if len(raw) != size:
            raise ValueError(f"Recovery object changed during read: {path}")
        if len(raw) > self.MAX_BYTES or digest(raw) != expected:
            raise ValueError(f"Recovery checksum mismatch: {path}")
        return json.loads(raw.decode("utf-8"))

    def _write(self, path, raw):
        if len(raw) > self.MAX_BYTES:
            raise ValueError("Recovery object exceeds size limit")
        path.parent.mkdir(parents=True, exist_ok=True)
        checked_path(self.root, path.parent)
        # Names are new for each transaction; no valid older file is overwritten.
        try:
            with path.open("xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            if path.read_bytes() != raw:
                raise ValueError(f"Recovery name collision: {path}")
        if self._read(path, digest(raw)) != json.loads(raw):
            raise ValueError(f"Recovery read-back failed: {path}")

    def _files(self, kind):
        if not self.root.exists():
            return []
        checked_path(self.root, self.root)
        found = []
        for path in self.root.iterdir():
            match = self.NAME.fullmatch(path.name)
            if match and match[1] == kind:
                found.append((int(match[2]), path, match[3]))
                if len(found) > 256:
                    raise ValueError("Too many recovery manifests; preserve and inspect archive")
        return sorted(found, key=lambda item: (item[0], item[1].name), reverse=True)

    def load(self):
        self.warning = ""
        catalogs = self._files("catalog")
        commits = self._files("commit")
        if not catalogs and not commits:
            return None
        errors = []
        catalog_data = None
        for revision, path, checksum in catalogs:
            try:
                data = self.normalize(self._read(path, checksum))
                catalog_data = data
                self._catalog = path.name
                self._catalog_signature = self._membership(data)
                self.loaded_revision = revision
                break
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        if catalog_data is None:
            raise ValueError("No valid recovery catalog: " + "; ".join(errors))

        # The newest valid catalog fences deletions. Older memberships must not
        # resurrect removed targets/history even when the newest commit is torn.
        manifests = []
        for revision, path, checksum in commits:
            try:
                value = self._read(path, checksum)
                if not isinstance(value, dict):
                    raise ValueError(f"Invalid recovery manifest: {path}")
                if value.get("catalog") != self._catalog:
                    continue
                if (value.get("revision") != revision or not isinstance(value.get("records"), dict)
                        or not isinstance(value.get("metadata"), dict)):
                    raise ValueError(f"Invalid recovery manifest: {path}")
                expected = {t["target_id"] for t in catalog_data["targets"]}
                if set(value["records"]) != expected:
                    raise ValueError(f"Recovery membership mismatch: {path}")
                if not manifests:
                    try:
                        records, cache = [], {}
                        for seed in catalog_data["targets"]:
                            identity = seed["target_id"]
                            name = value["records"][identity]
                            match = self.OBJECT.fullmatch(name) if isinstance(name, str) else None
                            if not match:
                                raise ValueError("Invalid recovery object name")
                            record = self._read(self.root / "objects" / name, match[1])
                            if not isinstance(record, dict) or record.get("target_id") != identity:
                                raise ValueError("Recovery record identity mismatch")
                            records.append(record)
                            cache[identity] = (match[1], name)
                        data = self.normalize(dict(value["metadata"], targets=records))
                    except (OSError, ValueError) as exc:
                        errors.append(str(exc))
                    else:
                        self._records = cache
                        self.loaded_revision = revision
                        self.warning = "; ".join(dict.fromkeys(errors))
                        return data
                manifests.append((revision, value))
            except (OSError, ValueError) as exc:
                errors.append(str(exc))

        if manifests:
            revision, newest = manifests[0]
            records, cache = [], {}
            recovered = 0
            for seed in catalog_data["targets"]:
                identity = seed["target_id"]
                record = None
                for index, (_number, manifest) in enumerate(manifests):
                    name = manifest["records"][identity]
                    match = self.OBJECT.fullmatch(name) if isinstance(name, str) else None
                    try:
                        if not match:
                            raise ValueError("Invalid recovery object name")
                        candidate = self._read(self.root / "objects" / name, match[1])
                        if candidate.get("target_id") != identity:
                            raise ValueError("Recovery record identity mismatch")
                        # Validate each row with this catalog's groups before reuse.
                        self.normalize(dict(catalog_data, targets=[candidate],
                                            root_order=None) | {
                            "root_order": [g["group_id"] for g in catalog_data["groups"]] +
                            ([identity] if not candidate["group_id"] else []),
                            "completion_outbox": []})
                        record = candidate
                        cache[identity] = (match[1], name)
                        recovered += bool(index)
                        break
                    except (OSError, ValueError, TypeError, KeyError) as exc:
                        errors.append(str(exc))
                if record is None:
                    record = seed
                    recovered += 1
                records.append(record)
            data = self.normalize(dict(newest["metadata"], targets=records))
            self.loaded_revision = revision
            self._records = cache
            if recovered:
                errors.append(f"Recovered {recovered} records from older committed data")
        else:
            data = catalog_data
            self._records = {}
            errors.append("Latest progress unavailable; retained the imported roster")
        self.warning = "; ".join(dict.fromkeys(errors))
        return data

    def save(self, data, revision):
        self.root.mkdir(parents=True, exist_ok=True)
        checked_path(self.root, self.root)
        signature = self._membership(data)
        self.warning = ""
        if self._catalog is None:
            # A valid live snapshot may rebuild protection without destroying
            # damaged archive evidence when every old catalog is unreadable.
            try:
                self.load()
            except ValueError as exc:
                self.warning = f"Old recovery evidence retained: {exc}"
                self._catalog_signature = None
                self._records = {}
        elif (catalogs := self._files("catalog")) and catalogs[0][1].name != self._catalog:
            # A second store instance may have committed a membership change.
            # Do not reuse an older catalog and undo the deletion fence.
            self.load()
        if signature != self._catalog_signature:
            raw = encode(data)
            name = f"catalog-{revision:020d}-{digest(raw)}.json"
            self._write(self.root / name, raw)
            self._catalog, self._catalog_signature = name, signature
        refs, cache = {}, {}
        for target in data["targets"]:
            raw = encode(target)
            checksum = digest(raw)
            identity = target["target_id"]
            previous = self._records.get(identity)
            if (previous and previous[0] == checksum
                    and (self.root / "objects" / previous[1]).is_file()):
                name = previous[1]
            else:
                name = f"{checksum}-{uuid4().hex}.json"
                self._write(self.root / "objects" / name, raw)
            refs[identity] = name
            cache[identity] = (checksum, name)
        metadata = {key: value for key, value in data.items() if key != "targets"}
        raw = encode({"revision": revision, "catalog": self._catalog,
                      "records": refs, "metadata": metadata})
        name = f"commit-{revision:020d}-{digest(raw)}.json"
        self._write(self.root / name, raw)
        self._records = cache
        self.loaded_revision = revision
        self._prune()

    def _prune(self):
        commits = self._files("commit")
        catalogs = self._files("catalog")
        # Batch GC; at most twice the retained generations, without rescanning
        # every old manifest on each normal progress commit.
        if len(commits) <= self.KEEP_COMMITS * 2 and len(catalogs) <= self.KEEP_CATALOGS * 2:
            return
        kept = commits[:self.KEEP_COMMITS]
        refs, catalog_names = set(), {p.name for _, p, _ in catalogs[:self.KEEP_CATALOGS]}
        # If any retained manifest is damaged, keep the entire scene for recovery.
        for _, path, checksum in kept:
            manifest = self._read(path, checksum)
            refs.update(manifest["records"].values())
            catalog_names.add(manifest["catalog"])
        obsolete = [p for _, p, _ in commits[self.KEEP_COMMITS:]]
        obsolete += [p for _, p, _ in catalogs if p.name not in catalog_names]
        objects = self.root / "objects"
        if objects.exists():
            for path in objects.iterdir():
                match = self.OBJECT.fullmatch(path.name)
                if match and path.name not in refs:
                    # Unknown/damaged data is evidence, never automatic garbage.
                    try:
                        self._read(path, match[1])
                    except ValueError:
                        self.warning += f" Damaged recovery object retained: {path.name}."
                        continue
                    obsolete.append(path)
        for path in obsolete:
            checked_path(self.root, path)
            path.unlink()
