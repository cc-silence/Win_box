"""版本号解析和比较工具。

主要作用：把软件版本字符串解析为可比较结构，并判断远端版本是否比本地版本新。

输入参数：版本字符串，例如 `v1.2.3`、`140.12.0esr`、`1.0.0-rc1`。

返回值：`parse_version()` 返回解析元组或 None；`compare_versions()` 返回 1/0/-1
或 None；`is_newer_version()` 返回布尔值。

副作用：无。只处理字符串，不读写文件、不调用网络、不修改 UI。
"""

import re


_VERSION_PATTERN = re.compile(
    r"^[vV]?"
    r"(\d+(?:\.\d+)*)"
    r"(?:esr)?"
    r"(?:[-._](?:alpha|beta|rc|dev|pre|patch|p\d*))?"
    r"(?:\+[a-zA-Z0-9.]+)?$"
)

_PRERELEASE_ORDER = {
    "dev": 0,
    "alpha": 1,
    "a": 1,
    "beta": 2,
    "b": 2,
    "rc": 3,
    "pre": 3,
    "patch": 4,
    "p": 4,
}


def parse_version(version_str):
    """将版本号字符串解析为可比较的元组。"""

    text = str(version_str or "").strip()
    if not text:
        return None
    match = _VERSION_PATTERN.match(text)
    if not match:
        return None
    core = match.group(1)
    segments = tuple(int(x) for x in core.split("."))
    prerelease = None
    prerelease_match = re.search(r"[-._](alpha|beta|rc|dev|pre|patch|p\d*)", text.lower())
    if prerelease_match:
        tag = prerelease_match.group(1).rstrip("0123456789")
        prerelease = _PRERELEASE_ORDER.get(tag, 99)
    prefix = ""
    if text.startswith(("v", "V")):
        prefix = text[0]
    return (prefix, segments, prerelease, "")


def compare_versions(version_a, version_b):
    """比较两个版本号。返回 1/0/-1 或 None（无法解析）。"""

    va = parse_version(version_a)
    vb = parse_version(version_b)
    if va is None or vb is None:
        return None
    sa, sb = va[1], vb[1]
    max_len = max(len(sa), len(sb))
    sa = sa + (0,) * (max_len - len(sa))
    sb = sb + (0,) * (max_len - len(sb))
    if sa > sb:
        return 1
    if sa < sb:
        return -1
    pa, pb = va[2], vb[2]
    if pa is None and pb is not None:
        return 1
    if pa is not None and pb is None:
        return -1
    if pa is not None and pb is not None:
        if pa > pb:
            return -1
        if pa < pb:
            return 1
    return 0


def is_newer_version(latest, current):
    """判断 latest 是否比 current 新。"""

    result = compare_versions(latest, current)
    if result is None:
        return str(latest or "") != str(current or "")
    return result > 0
