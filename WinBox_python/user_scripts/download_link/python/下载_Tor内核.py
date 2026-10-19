"""从 Tor 官方内核页面读取 Windows 正式版 Expert Bundle 链接。"""

import argparse
from html.parser import HTMLParser
import json
import re
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit

SOFTWARE_NAME = "Tor 内核"
DOWNLOAD_PAGE = "https://download.torproject.org/tor/"
REQUEST_TIMEOUT = 12
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
BUNDLE_PATTERN = re.compile(
    r"/torbrowser/(?P<version>\d+(?:\.\d+)+)/"
    r"tor-expert-bundle-windows-x86_64-(?P=version)\.tar\.gz$"
)


class BundleLinks(HTMLParser):
    """只接收官方分发站的 x64 正式版链接，排除测试版和签名文件。"""

    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        url = urljoin(DOWNLOAD_PAGE, href)
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname != "dist.torproject.org"
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            return
        match = BUNDLE_PATTERN.fullmatch(parsed.path)
        if match and not parsed.query and not parsed.fragment:
            self.links.append((match.group("version"), url))


def parse_bundle(html):
    """选择官网实际发布的最新正式版，不根据浏览器版本拼造下载链接。"""
    parser = BundleLinks()
    parser.feed(html)
    if not parser.links:
        raise ValueError("Tor 官方内核页面中没有找到 Windows x64 正式版下载链接")
    return max(parser.links, key=lambda item: tuple(int(p) for p in item[0].split(".")))


def fetch_download_page():
    """继承 WinBox 指定的代理通道，有界读取页面并正常校验证书。"""
    request = urllib.request.Request(DOWNLOAD_PAGE, headers={"User-Agent": USER_AGENT})
    with urllib.request.build_opener().open(request, timeout=REQUEST_TIMEOUT) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Tor 官方页面响应过大，请稍后重试")
    return raw.decode("utf-8")


def main():
    """保持检测脚本原有 JSON 协议及 x64 产物类型。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    parser.parse_args()
    try:
        version, url = parse_bundle(fetch_download_page())
        result = {
            "success": True, "name": SOFTWARE_NAME, "version": version,
            "url": url, "filename": urlsplit(url).path.rsplit("/", 1)[-1],
            "architecture": "x64", "source": DOWNLOAD_PAGE,
            "notes": "Tor 官方内核页面提供的 Windows x64 正式版。",
        }
        code = 0
    except (urllib.error.URLError, OSError, ValueError) as error:
        result = {
            "success": False, "name": SOFTWARE_NAME, "source": DOWNLOAD_PAGE,
            "error": f"Tor 内核检测失败：{error}",
        }
        code = 1
    print(json.dumps(result, ensure_ascii=False), flush=True)
    raise SystemExit(code)


if __name__ == "__main__":
    main()
