"""更新包签名校验与本次任务内的结果复用；不写入持久缓存。"""

from pathlib import Path
import subprocess
import time
from modules.platform_services.file_signature import inspect_signature

RECEIPT_KEY = "_signature_receipt"
RESULT_KEY = "_signature_preflight_result"


def _identity(path, publisher):
    """返回安装包路径、文件身份和发布者条件，不读取包内容。"""
    path = Path(path).resolve(strict=True)
    stat = path.stat()
    return (str(path).casefold(), stat.st_dev, stat.st_ino, stat.st_size,
            stat.st_mtime_ns, stat.st_ctime_ns, publisher)


def receipt_is_current(path, config):
    """只接受五分钟内且文件未变的本次签名成功结果。"""
    receipt = config.get(RECEIPT_KEY)
    if not isinstance(receipt, tuple) or len(receipt) != 2:
        return False
    try:
        publisher = ""
        return (0 <= time.monotonic() - receipt[1] < 300
                and receipt[0] == _identity(path, publisher))
    except (OSError, ValueError, TypeError):
        return False


def verify_signature(path, config, name):
    """\u590d\u7528\u516c\u5171\u7cfb\u7edf\u9a8c\u7b7e\uff0c\u4ec5\u5bf9\u672c\u6b21\u4efb\u52a1\u4e2d\u6587\u4ef6\u672a\u53d8\u7684\u6210\u529f\u7ed3\u679c\u7f13\u5b58\u3002"""
    if receipt_is_current(path, config):
        return True, "\u7b7e\u540d\u9a8c\u8bc1\u901a\u8fc7"
    config.pop(RECEIPT_KEY, None)
    publisher = ""
    try:
        before = _identity(path, publisher)
        result = inspect_signature(path, timeout=60)
        status = result.get("status", "unavailable")
        detail = str(result.get("detail", "") or "")[:500]
        if status != "valid":
            reasons = {"invalid": "\u6587\u4ef6\u7b7e\u540d\u6821\u9a8c\u4e0d\u901a\u8fc7",
                       "unsigned": "\u6587\u4ef6\u672a\u7b7e\u540d",
                       "unsupported": "\u8be5\u6587\u4ef6\u683c\u5f0f\u4e0d\u652f\u6301\u6570\u5b57\u7b7e\u540d\u6821\u9a8c"}
            reason = reasons.get(status, "\u6682\u65f6\u65e0\u6cd5\u5b8c\u6210\u7b7e\u540d\u9a8c\u8bc1")
            return False, f"{name} {reason}" + (f"\uff1a{detail}" if detail else "")
        if before != _identity(path, publisher):
            return False, f"{name} \u5b89\u88c5\u5305\u5728\u7b7e\u540d\u68c0\u67e5\u671f\u95f4\u53d1\u751f\u53d8\u5316\uff0c\u8bf7\u91cd\u8bd5"
        config[RECEIPT_KEY] = (before, time.monotonic())
        return True, "\u7b7e\u540d\u9a8c\u8bc1\u901a\u8fc7"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, f"{name} \u7b7e\u540d\u9a8c\u8bc1\u5931\u8d25\uff1a{exc}"
