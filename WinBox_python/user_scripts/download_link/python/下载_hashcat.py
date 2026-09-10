"""获取 hashcat 最新版本和 Windows 压缩包下载链接。

只负责查询下载信息并以 JSON 输出给 WinBox，
真正的下载、解压裁剪由 WinBox 下载队列和更新脚本执行。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Dict, List


SOFTWARE_NAME = "hashcat"
HOME_PAGE_URL = "https://hashcat.net/hashcat/"
DOWNLOAD_HOST = "https://hashcat.net/"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
PATTERN = r"files/hashcat-(?P<ver>\d+\.\d+\.\d+)\.7z$"
ALLOW_INSECURE_SSL_FALLBACK = True


class LinkParser(HTMLParser):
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
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def fetch_text(url: str) -> tuple[str, bool]:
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
                fail(f"请求 hashcat 官网失败：{fallback_error}")
        fail(f"请求 hashcat 官网失败：{error}")


def find_download(html: str) -> Dict[str, str]:
    parser = LinkParser()
    parser.feed(html)
    candidates: List[Dict[str, str]] = []
    for href in parser.links:
        match = re.search(PATTERN, href, flags=re.IGNORECASE)
        if not match:
            continue
        version = match.group("ver")
        url = urllib.request.urljoin(DOWNLOAD_HOST, href)
        filename = href.rsplit("/", 1)[-1].split("?", 1)[0]
        candidates.append({"version": version, "url": url, "filename": filename})
    if not candidates:
        fail("没有在 hashcat 官网找到匹配的 Windows 压缩包链接。")

    def key(item: Dict[str, str]) -> tuple:
        return tuple(int(part) for part in re.findall(r"\d+", item["version"]))

    return max(candidates, key=key)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    arch = (args.arch or "x64").lower()
    if arch != "x64":
        fail("hashcat 随包只提供 x64，请在软件配置中只勾选 x64。", architecture=arch)
    html, insecure_ssl = fetch_text(HOME_PAGE_URL)
    download = find_download(html)
    notes = "hashcat 官网 7z 直链（x64）；更新脚本解压后只保留 22000/2500 所需文件。"
    if insecure_ssl:
        notes += " 本机证书链校验失败，本次已降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": download["version"],
            "url": download["url"],
            "filename": download["filename"],
            "architecture": "x64",
            "source": HOME_PAGE_URL,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
