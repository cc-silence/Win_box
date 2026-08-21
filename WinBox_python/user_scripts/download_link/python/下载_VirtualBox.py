"""获取 VirtualBox 最新版本、Windows 安装包和扩展包下载链接。

从 virtualbox.org/wiki/Downloads 页面解析 HTML，
提取 VirtualBox-*-Win.exe 和 Oracle_VirtualBox_Extension_Pack-*.vbox-extpack 下载链接，
通过 downloads 列表一次性输出两个文件，WinBox 下载页会顺序下载。
"""

from __future__ import annotations

import json
import os
import re
import ssl
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Dict, List
from urllib.parse import urljoin


SOFTWARE_NAME = "VirtualBox"
DOWNLOAD_PAGE = "https://www.virtualbox.org/wiki/Downloads"
DOWNLOAD_ROOT = "https://download.virtualbox.org/virtualbox/"
LATEST_VERSION_URL = DOWNLOAD_ROOT + "LATEST.TXT"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 20
# Windows Python 证书链可能不完整，需要降级重试
ALLOW_INSECURE_SSL_FALLBACK = True


class LinkParser(HTMLParser):
    """从网页里提取所有 a 标签链接。"""

    def __init__(self) -> None:
        super().__init__()
        self.links: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple]) -> None:
        if tag.lower() != "a":
            return
        for name, value in attrs:
            if name.lower() == "href" and value:
                self.links.append(value.strip())


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 后续执行器可以直接解析的 JSON。"""
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON。"""
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断是否为证书校验失败。"""
    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def fetch_text(url: str) -> tuple[str, bool]:
    """下载文本页面并按 UTF-8 读取。

    返回值：(页面文本, 是否使用了证书降级)
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            return response.read().decode(charset, errors="replace"), False
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as response:
                    charset = response.headers.get_content_charset() or "utf-8"
                    return response.read().decode(charset, errors="replace"), True
            except urllib.error.URLError as fallback_error:
                raise RuntimeError(fallback_error) from fallback_error
        raise RuntimeError(error) from error


def _resolve_url(href: str, base_url: str = DOWNLOAD_PAGE) -> str:
    """把页面中的 href 转为完整 URL。"""
    return urljoin(base_url, href)


def find_downloads(html: str, base_url: str = DOWNLOAD_PAGE) -> tuple[Dict[str, str], str | None]:
    """从 VirtualBox 下载页面提取主安装包和扩展包链接。

    返回值：(主安装包 dict, 扩展包 URL 或 None)。
    主安装包 dict 包含 version、url、filename。
    """
    parser = LinkParser()
    parser.feed(html)

    # 匹配 VirtualBox-7.2.12-174389-Win.exe 这类链接
    exe_pattern = re.compile(r"VirtualBox-(\d+\.\d+\.\d+)-\d+-Win\.exe")
    # 匹配 Oracle_VirtualBox_Extension_Pack-7.2.12.vbox-extpack
    extpack_pattern = re.compile(r"Oracle_VirtualBox_Extension_Pack-(\d+\.\d+\.\d+)\.vbox-extpack")

    exe_candidates: List[Dict[str, str]] = []
    extpack_url: str | None = None

    for href in parser.links:
        exe_match = exe_pattern.search(href)
        if exe_match:
            version = exe_match.group(1)
            url = _resolve_url(href, base_url)
            filename = href.rsplit("/", 1)[-1]
            exe_candidates.append({
                "version": version,
                "url": url,
                "filename": filename,
            })

        extpack_match = extpack_pattern.search(href)
        if extpack_match:
            extpack_url = _resolve_url(href, base_url)

    if not exe_candidates:
        raise RuntimeError("没有在 VirtualBox 下载页面找到 Windows 安装包链接")

    best = max(exe_candidates, key=lambda item: [int(x) for x in item["version"].split(".")])
    return best, extpack_url


def main() -> None:
    """脚本入口：获取页面、解析版本和链接、输出 JSON。"""
    source = DOWNLOAD_PAGE
    insecure_ssl = False
    try:
        html, insecure_ssl = fetch_text(DOWNLOAD_PAGE)
        exe_info, extpack_url = find_downloads(html)
    except (RuntimeError, ValueError) as page_error:
        # 官网 Wiki 页面偶尔会被代理返回 410/5xx，但官方下载镜像目录仍可用。
        # 先读取稳定的 LATEST.TXT，再从对应版本目录解析文件名，避免猜测 build 号。
        try:
            latest_text, latest_insecure = fetch_text(LATEST_VERSION_URL)
            version_match = re.search(r"\d+\.\d+\.\d+", latest_text)
            if not version_match:
                raise RuntimeError("LATEST.TXT 中没有找到有效版本号")
            version = version_match.group(0)
            mirror_url = f"{DOWNLOAD_ROOT}{version}/"
            mirror_html, mirror_insecure = fetch_text(mirror_url)
            exe_info, extpack_url = find_downloads(mirror_html, mirror_url)
            source = mirror_url
            insecure_ssl = latest_insecure or mirror_insecure
        except Exception as mirror_error:
            fail(
                f"请求 VirtualBox 下载页面失败：{page_error}；官方镜像回退也失败：{mirror_error}"
            )

    notes = "VirtualBox 官网直链。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"

    # 构建 downloads 列表：主安装包 + 扩展包
    downloads = [
        {
            "url": exe_info["url"],
            "filename": exe_info["filename"],
            "name": "VirtualBox 主安装包",
        },
    ]
    if extpack_url:
        extpack_filename = extpack_url.rsplit("/", 1)[-1]
        downloads.append({
            "url": extpack_url,
            "filename": extpack_filename,
            "name": "VirtualBox Extension Pack",
        })
        notes += f" 已同时获取扩展包 {extpack_filename}。"

    output_json({
        "success": True,
        "name": SOFTWARE_NAME,
        "version": exe_info["version"],
        "url": exe_info["url"],
        "filename": exe_info["filename"],
        "downloads": downloads,
        "architecture": "x64",
        "source": source,
        "notes": notes,
    })


if __name__ == "__main__":
    main()
