"""获取 Bitvise SSH Client 最新版本和下载链接。

Bitvise SSH Client 使用固定下载地址（dl.bitvise.com/BvSshClient-Inst.exe），
该地址始终指向最新版本。脚本从官网版本页提取当前版本号，输出标准 JSON。
"""

from __future__ import annotations

import json
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Dict


# ==================== 用户常改配置区 ====================
SOFTWARE_NAME = "Bitvise SSH Client"
DOWNLOAD_URL = "https://dl.bitvise.com/BvSshClient-Inst.exe"
VERSION_PAGE = "https://bitvise.com/ssh-client-download"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
# 有些 Windows Python 环境的 OpenSSL 证书链不完整，会导致请求失败。
# True 表示只在"证书校验失败"时降级重试；正常网络仍然优先使用安全校验。
ALLOW_INSECURE_SSL_FALLBACK = True


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def fetch_version_page() -> str:
    """下载 Bitvise SSH Client 版本页面，返回 HTML 文本。"""
    request = urllib.request.Request(VERSION_PAGE, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as response:
                    return response.read().decode("utf-8", errors="replace")
            except urllib.error.URLError as fallback_error:
                fail(f"请求 Bitvise 版本页失败：{fallback_error}", source=VERSION_PAGE)
        fail(f"请求 Bitvise 版本页失败：{error}", source=VERSION_PAGE)


def extract_version(html: str) -> str:
    """从 Bitvise 版本页 HTML 中提取最新版本号。

    Bitvise 的版本页通过 <p>Current version: 9.65, size: 26.2 MB</p>
    这样的段落表示最新版本。使用正则提取第一个匹配的版本号。
    """
    pattern = re.compile(r"Current version:\s*([\d.]+)", re.IGNORECASE)
    match = pattern.search(html)
    if not match:
        fail("未在 Bitvise 版本页找到版本号。", source=VERSION_PAGE)
    return match.group(1).strip()


def main() -> None:
    html = fetch_version_page()
    version = extract_version(html)
    notes = "Bitvise SSH Client 官网下载，固定链接指向最新版本。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": DOWNLOAD_URL,
            "filename": "BvSshClient-Inst.exe",
            "architecture": "x86",
            "source": VERSION_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
