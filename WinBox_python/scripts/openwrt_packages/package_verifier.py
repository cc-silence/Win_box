"""OpenWrt 离线软件包文件校验。"""

import hashlib
from pathlib import Path


def sha256_file(path):
    """流式计算文件 SHA256，避免将整个 IPK 读入内存。"""

    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        while True:
            block = file.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def verify_package_file(path, expected_size, expected_sha256):
    """验证文件存在、大小和 SHA256；不匹配时返回具体原因。"""

    target = Path(path)
    if int(expected_size or 0) <= 0:
        return False, f"清单缺少有效文件大小：{target.name}"
    if len(str(expected_sha256 or "")) != 64:
        return False, f"清单缺少有效 SHA256：{target.name}"
    if not target.is_file():
        return False, f"缺少文件：{target}"
    if target.stat().st_size != int(expected_size):
        return False, f"文件大小不一致：{target.name}"
    if sha256_file(target).lower() != str(expected_sha256).lower():
        return False, f"SHA256 不一致：{target.name}"
    return True, ""
