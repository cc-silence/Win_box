"""计算 OpenWrt 离线用户态软件包依赖闭包。"""

import re


DEVICE_PROVIDED = {
    "base-files", "busybox", "kernel", "libc", "opkg", "apk-mbedtls",
}


def normalize_dependency(value):
    """去掉版本约束，返回按优先顺序排列的候选包名。"""

    candidates = []
    for alternative in str(value or "").split("|"):
        name = re.sub(r"\s*\([^)]*\)\s*$", "", alternative).strip()
        if name:
            candidates.append(name)
    return tuple(candidates)


def resolve_dependency_closure(records, roots):
    """从根包递归计算离线闭包。

    返回 `(resolved, unresolved)`；resolved 已按依赖优先顺序排列。内核、libc 等设备基础包
    只进入 unresolved/device-provided，不会被下载器拿来覆盖路由器固件。
    """

    by_name = {}
    providers = {}
    for record in records:
        by_name.setdefault(record.name, record)
        for provided in record.provides:
            for name in normalize_dependency(provided):
                providers.setdefault(name, record)
    resolved = []
    visited = set()
    unresolved = []

    def visit(name):
        if name in visited:
            return
        visited.add(name)
        if name in DEVICE_PROVIDED or name.startswith("kmod-"):
            unresolved.append({"name": name, "reason": "device-provided"})
            return
        record = by_name.get(name) or providers.get(name)
        if record is None:
            unresolved.append({"name": name, "reason": "not-found-in-indexes"})
            return
        for dependency in record.depends:
            candidates = normalize_dependency(dependency)
            selected = next(
                (candidate for candidate in candidates if candidate in by_name or candidate in providers or candidate in DEVICE_PROVIDED),
                candidates[0] if candidates else "",
            )
            if selected:
                visit(selected)
        resolved.append(record)

    for root in roots:
        visit(str(root))
    return tuple(resolved), tuple(unresolved)
