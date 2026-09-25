"""信号名称候选：只使用真实 SSID 字节，不改写用户字典及完成历史。"""

import hashlib
from pathlib import Path

from modules.platform_services.owned_cache import checked_path


def candidate_for_target(target):
    """返回可作为 WPA 口令的名称；未知、有损或不足八字节时不猜测。"""
    try:
        if target.ssid_hex:
            value = bytes.fromhex(target.ssid_hex)
        else:
            name = target.ssid
            if not name or name == "__hidden__" or "\ufffd" in name:
                return b""
            value = name.encode("utf-8")
    except (ValueError, UnicodeError):
        return b""
    return value if 8 <= len(value) <= 32 else b""


def result_password(value):
    """返回现有结果协议支持的无损口令，不把控制字符写成多行结果。"""
    try:
        text = value.decode("utf-8")
    except UnicodeError:
        text = ""
    if not text or text.startswith("$HEX[") or any(ord(char) < 32 or ord(char) == 127 for char in text):
        return "$HEX[" + value.hex() + "]"
    return text


def candidates_for_targets(targets):
    """冻结表格中的有效名称，按原始字节去重排序，不受选择、隐私和行顺序影响。"""
    return tuple(sorted({value for target in targets if (value := candidate_for_target(target))}))


def dictionary_for_plan(plan):
    """为 GPU 写入单条十六进制候选，稳定路径供本项重试使用；不覆盖未知文件。"""
    value = plan.ssid_candidate
    if not 8 <= len(value) <= 32:
        raise ValueError("信号名称候选无效，需为 8–32 字节的真实 SSID。")
    root = Path(plan.session_dir)
    root.mkdir(parents=True, exist_ok=True)
    checked_path(Path(root.anchor), root)
    path = root / ("ssid-" + hashlib.sha256(value).hexdigest()[:20] + ".txt")
    payload = b"$HEX[" + value.hex().encode("ascii") + b"]\n"
    if path.exists():
        stamp = checked_path(root, path)
        if stamp.st_size != len(payload) or path.read_bytes() != payload:
            raise ValueError("信号名称候选文件内容异常，请检查工作目录；未覆盖原文件。")
    else:
        with path.open("xb") as stream:
            stream.write(payload)
    return str(path)
