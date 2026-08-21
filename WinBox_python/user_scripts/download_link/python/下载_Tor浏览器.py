"""获取 Tor 浏览器 (Tor Browser) 最新版本和 Windows 便携版下载链接。

Tor 浏览器通过 torproject.org 官网发布 Windows 便携版（自解压 exe），
版本号包含在下载链接的文件名中。本脚本通过抓取官网下载页面来获取最新版本。

注意：Tor 从 15.0 起已不再发布 32 位（i686）便携版，脚本固定为 x86_64。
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
SOFTWARE_NAME = "Tor 浏览器"
DOWNLOAD_PAGE = "https://www.torproject.org/download/"
DIST_HOST = "https://www.torproject.org"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
REQUEST_TIMEOUT = 30
# 匹配 Windows 便携版下载链接：href="/dist/torbrowser/版本号/tor-browser-windows-x86_64-portable-版本号.exe"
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
        if "CERTIFICATE_VERIFY_FAILED" in str(err):
            context = ssl._create_unverified_context()
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as response:
                return response.read().decode("utf-8", errors="replace"), True
        fail(f"无法连接到 {url}：{err}", source=url)


def fetch_download_page() -> Tuple[str, bool]:
    """下载 Tor 浏览器下载页面 HTML。"""
    return _urlopen_with_fallback(DOWNLOAD_PAGE)


def parse_download_info(html: str) -> Dict[str, str]:
    """从 HTML 中提取最新 Windows 便携版下载信息。

    在下载页面中查找匹配 DOWNLOAD_LINK_PATTERN 的链接，
    取版本号最新的一个。Tor 已不再发布 32 位便携版，固定为 x86_64。
    """
    candidates = []
    for match in DOWNLOAD_LINK_PATTERN.finditer(html):
        href = match.group(1)
        version = match.group(2)
        candidates.append({
            "version": version,
            "architecture": "x64",
            "url": DIST_HOST + href,
            "filename": href.rsplit("/", 1)[-1],
        })

    if not candidates:
        fail("在 Tor 浏览器下载页面中未找到 Windows 便携版下载链接。", source=DOWNLOAD_PAGE)

    # 按版本号排序取最新
    candidates.sort(key=lambda c: [int(x) for x in c["version"].split(".")])
    return candidates[-1]


def main() -> None:
    """脚本入口：抓取 Tor 浏览器下载页面、提取最新版本、输出下载信息。

    Tor 已不再发布 32 位便携版，脚本固定为 x86_64。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()

    try:
        html, insecure_ssl = fetch_download_page()
        info = parse_download_info(html)
    except SystemExit:
        raise
    except Exception as err:
        fail(f"获取版本信息失败：{err}", source=DOWNLOAD_PAGE)

    notes = (
        f"Tor 浏览器官方直链；版本 {info['version']}，"
        f"架构 {info['architecture']}。"
    )
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": info["version"],
            "url": info["url"],
            "filename": info["filename"],
            "architecture": info["architecture"],
            "source": DOWNLOAD_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
