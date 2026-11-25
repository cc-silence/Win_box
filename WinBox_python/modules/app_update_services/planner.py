"""\u6839\u636e\u672c\u673a\u6587\u4ef6\u5185\u5bb9\u751f\u6210\u66f4\u65b0\u8ba1\u5212\uff0c\u4e0d\u4f9d\u8d56\u4e2d\u95f4\u7248\u672c\u3002"""
import hashlib
import json
from pathlib import Path
from .catalog import managed_path, BASELINE

# 这些目录不会被运行中的 WinBox 独占，可在程序运行时直接替换。
INPLACE_ROOTS = frozenset({"user_scripts", "images", "themes"})


def requires_restart(plan):
    """计划里只要涉及主程序、DLL 或其他受占用资源，就必须走重启替换。"""
    return any(item["path"].split("/", 1)[0] not in INPLACE_ROOTS
               for item in list(plan.get("files", [])) + list(plan.get("removed", [])))


def sha256_file(path, cancel=lambda:False):
    result=hashlib.sha256()
    with Path(path).open("rb") as stream:
        while True:
            if cancel(): raise InterruptedError("Update cancelled")
            block=stream.read(1024*1024)
            if not block: break
            result.update(block)
    return result.hexdigest()

def safe_target(root, relative):
    """\u7981\u6b62\u901a\u8fc7\u7b26\u53f7\u94fe\u63a5\u6216\u76ee\u5f55\u8054\u63a5\u5199\u51fa\u5b89\u88c5\u76ee\u5f55\u3002"""
    root=Path(root).resolve(); target=root/managed_path(relative)
    cursor=target
    while cursor!=root:
        if cursor.is_symlink() or (cursor.exists() and getattr(cursor.stat(),"st_file_attributes",0)&0x400):
            raise ValueError("Linked update target: "+relative)
        cursor=cursor.parent
    if not target.resolve().is_relative_to(root): raise ValueError("Escaping target")
    if target.exists() and not target.is_file(): raise ValueError("Update target is not a file: "+relative)
    return target

def baseline(root):
    path=Path(root)/BASELINE
    if not path.is_file(): return {}
    if path.stat().st_size>8*1024*1024: raise ValueError("Installation baseline too large")
    data=json.loads(path.read_text(encoding="utf-8"))
    return {managed_path(item["path"]):item["sha256"] for item in data["files"]}

class FingerprintCache:
    """复用未变文件的校验结果，安装事务不使用缓存。"""
    def __init__(self):
        self.entries = {}

    @staticmethod
    def identity(path):
        stat = path.stat()
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
                stat.st_ctime_ns, getattr(stat, 'st_file_attributes', 0))

    def digest(self, path, cancel):
        if cancel(): raise InterruptedError('Update cancelled')
        key = str(path)
        before = self.identity(path)
        cached = self.entries.get(key)
        if cached is not None and cached[0] == before:
            return cached[1]
        digest = sha256_file(path, cancel)
        if before != self.identity(path):
            self.entries.pop(key, None)
            raise ValueError('File changed while checking update: ' + key)
        if len(self.entries) >= 12000: self.entries.clear()
        self.entries[key] = (before, digest)
        return digest


def preview_plan(root, catalog):
    """比较官方基线给出预计下载量，不作为安装依据。"""
    old = baseline(root)
    files = [item for item in catalog['files'] if old.get(item['path']) != item['sha256']]
    plan = {'files': files, 'removed': [], 'conflicts': [], 'unchanged': len(catalog['files'])-len(files),
            'download_bytes': sum(item['blob_size'] for item in files),
            'version': catalog['version'], 'estimated': True}
    plan["restart_required"] = requires_restart(plan)
    return plan


def make_plan(root,catalog,cancel=lambda:False,cache=None):
    """按官方版本替换受管文件；用户修改不阻挡更新，用户新增文件不在清单内不受影响。"""
    old=baseline(root); changes=[]; removed=[]; unchanged=0
    for item in catalog["files"]:
        target=safe_target(root,item["path"])
        if cancel(): raise InterruptedError('Update cancelled')
        local=(cache.digest(target,cancel) if cache else sha256_file(target,cancel)) if target.is_file() else None
        if local==item["sha256"]: unchanged+=1; continue
        # 官方版本未变时保留用户对非关键资源的自定义；官方版本一变就按官方版本替换。
        if local and old.get(item["path"])==item["sha256"] and item["path"].split("/")[0] in INPLACE_ROOTS:
            unchanged+=1; continue
        changes.append(dict(item,before=local))
    for relative in dict.fromkeys(catalog.get("retired",[])+catalog.get("retired_candidates",[])):
        if relative not in old and relative not in catalog.get('retired_hashes',{}):
            continue
        target=safe_target(root,relative)
        if target.is_file(): removed.append({"path":relative,"before":None})
    plan={"files":changes,"removed":removed,"conflicts":[],"unchanged":unchanged,
          "download_bytes":sum(item["blob_size"] for item in changes),"version":catalog["version"]}
    plan["restart_required"]=requires_restart(plan)
    return plan
