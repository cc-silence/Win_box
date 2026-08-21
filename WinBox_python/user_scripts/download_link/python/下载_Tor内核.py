"""获取 Tor 内核（Tor Expert Bundle）最新版本和 Windows 下载链接。

Tor Expert Bundle 包含 tor.exe、geoiplib、pluggable transports 等核心组件，
不包含 Firefox 浏览器界面。版本号与 Tor 浏览器同步。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Dict, Tuple


# ==================== 用户常改配置区 ====================
SOFTWARE_NAME = "Tor 内核"
DOWNLOAD_PAGE = "https://www.torproject.org/download/"
ARCHIVE_HOST = "https://archive.torproject.org"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
REQUEST_TIMEOUT = 30
# 匹配 Windows 便携版下载链接以获取版本号
# 例如：href="/dist/torbrowser/15.0.17/tor-browser-windows-x86_64-portable-15.0.17.exe"
DOWNLOAD_LINK_PATTERN = re.compile(
    r'href="(/dist/torbrowser/[\d.]+/tor-browser-windows-x86_64-portable-([\d.]+)\.exe)"',
    re.IGNORECASE,
)


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def _urlopen_with_fallback(url: str) -> Tuple[str, bool]:
    """下载 URL 内容，SSL 失败时降级为不验证证书重试一次。返回 (text, insecure_ssl)。"""
    headers = {"User-Agent": USER_AGENT}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.read().decode("utf-8", errors="replace"), False
    except urllib.error.URLError as err:
        reason = str(err)
        if "CERTIFICATE_VERIFY_FAILED" in reason:
            context = ssl._create_unverified_context()
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as response:
                return response.read().decode("utf-8", errors="replace"), True
        # 其他网络错误（代理不通、DNS 失败、连接超时等）统一处理
        fail(f"无法连接到 {DOWNLOAD_PAGE}：{reason}", source=DOWNLOAD_PAGE)


def fetch_download_page() -> Tuple[str, bool]:
    """下载 Tor 浏览器下载页面 HTML。"""
    return _urlopen_with_fallback(DOWNLOAD_PAGE)


def parse_version(html: str) -> str:
    """从 HTML 中提取最新版本号。

    在下载页面中查找匹配 DOWNLOAD_LINK_PATTERN 的链接，
    取版本号最新的一个。Expert Bundle 版本与 Tor 浏览器版本同步。
    """
    candidates = []
    for match in DOWNLOAD_LINK_PATTERN.finditer(html):
        version = match.group(2)
        candidates.append(version)

    if not candidates:
        fail("在 Tor 下载页面中未找到版本号。", source=DOWNLOAD_PAGE)

    # 按版本号排序取最新
    candidates.sort(key=lambda c: [int(x) for x in c.split(".")])
    return candidates[-1]


def main() -> None:
    """脚本入口：获取版本号，构建 Expert Bundle 下载信息。

    Tor 从 15.0 起已不再发布 32 位（i686）Expert Bundle。
    脚本固定为 x86_64。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()

    try:
        html, insecure_ssl = fetch_download_page()
        version = parse_version(html)
    except SystemExit:
        raise
    except Exception as err:
        fail(f"获取版本信息失败：{err}", source=DOWNLOAD_PAGE)

    filename = f"tor-expert-bundle-windows-x86_64-{version}.tar.gz"
    url = (
        f"{ARCHIVE_HOST}/tor-package-archive/torbrowser/{version}/"
        f"tor-expert-bundle-windows-x86_64-{version}.tar.gz"
    )

    notes = (
        f"Tor Expert Bundle x86_64，版本 {version}；"
        f"从 archive.torproject.org 官方归档获取。"
    )
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": url,
            "filename": filename,
            "architecture": "x64",
            "source": DOWNLOAD_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
