"""获取 7-Zip 最新版本和 Windows 安装包下载链接。

这个脚本是 WinBox 下载项的示例脚本，只负责输出下载信息，不负责真正下载文件。
后续 WinBox 下载队列会读取标准输出里的 JSON，再交给 aria2 或其他下载器处理。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import ssl
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Dict, List


# ==================== 用户常改配置区 ====================
# 下载其他官网直链类软件时，通常只需要修改这一段：
# 1. SOFTWARE_NAME：软件显示名称。
# 2. HOME_PAGE_URL：用于获取最新版本的页面。
# 3. DOWNLOAD_HOST：下载链接的站点根地址。
# 4. X64_PATTERN / X86_PATTERN：用于匹配下载文件名的正则表达式。
SOFTWARE_NAME = "7-Zip"
HOME_PAGE_URL = "https://www.7-zip.org/"
DOWNLOAD_HOST = "https://www.7-zip.org/"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 20
X64_PATTERN = r"7z(?P<num>\d+)-x64\.exe$"
X86_PATTERN = r"7z(?P<num>\d+)\.exe$"
# 有些 Windows Python 环境的 OpenSSL 证书链不完整，会导致官网下载失败。
# True 表示只在“证书校验失败”时降级重试；正常网络仍然优先使用安全校验。
ALLOW_INSECURE_SSL_FALLBACK = True


class LinkParser(HTMLParser):
    """从网页里提取所有 a 标签链接。

    7-Zip 首页的下载地址是普通 HTML 链接，不需要额外依赖 BeautifulSoup。
    使用标准库 HTMLParser 可以减少用户环境依赖。
    """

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
    """输出 WinBox 后续执行器可以直接解析的 JSON。

    标准输出只打印 JSON，不混入调试文字；调用方可以直接 json.loads(stdout)。
    """

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON，并使用非 0 退出码告诉调用方脚本失败。"""

    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断 urllib 错误是否属于本机证书链校验失败。"""

    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def fetch_text(url: str) -> tuple[str, bool]:
    """下载文本页面并按 UTF-8 读取。

    这里设置 User-Agent，避免部分站点拒绝默认 Python urllib 请求。
    返回值第二项表示是否使用了证书校验降级重试。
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
                fail(f"请求 7-Zip 官网失败：{fallback_error}")
        fail(f"请求 7-Zip 官网失败：{error}")


def current_architecture() -> str:
    """按当前系统架构选择默认安装包。

    64 位 Windows 下载 x64 安装包；其他情况回退到 32 位安装包。
    """

    machine = platform.machine().lower()
    return "x64" if machine in {"amd64", "x86_64"} else "x86"


def version_from_num(version_num: str) -> str:
    """把 7-Zip 文件名里的数字版本转换成人能看的版本号。

    例如 2409 转成 24.09，2301 转成 23.01。
    """

    if len(version_num) <= 2:
        return version_num
    return f"{version_num[:-2]}.{version_num[-2:]}"


def normalize_url(href: str) -> str:
    """把页面里的相对下载地址转换成绝对地址。"""

    return urllib.request.urljoin(DOWNLOAD_HOST, href)


def find_download(html: str, arch: str) -> Dict[str, str]:
    """从 7-Zip 首页链接中找到当前架构对应的最新安装包。"""

    parser = LinkParser()
    parser.feed(html)
    pattern = X64_PATTERN if arch == "x64" else X86_PATTERN

    candidates: List[Dict[str, str]] = []
    for href in parser.links:
        match = re.search(pattern, href, flags=re.IGNORECASE)
        if not match:
            continue
        version_num = match.group("num")
        candidates.append(
            {
                "version_num": version_num,
                "version": version_from_num(version_num),
                "url": normalize_url(href),
                "filename": href.rsplit("/", 1)[-1],
            }
        )

    if not candidates:
        fail(
            "没有在 7-Zip 官网首页找到匹配的安装包链接。",
            architecture=arch,
            pattern=pattern,
        )

    # 官网通常只展示一个最新版本；这里仍按数字排序，防止页面同时出现多个版本。
    return max(candidates, key=lambda item: int(item["version_num"]))


def main() -> None:
    """脚本入口：获取页面、解析版本和链接、输出 JSON。

    支持 --arch 参数指定架构（x64/x86），不传则自动检测当前系统。
    """

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    arch = args.arch or current_architecture()
    html, insecure_ssl = fetch_text(HOME_PAGE_URL)
    download = find_download(html, arch)
    notes = "7-Zip 官网直链；脚本按当前系统架构自动选择 x64 或 x86。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": download["version"],
            "url": download["url"],
            "filename": download["filename"],
            "architecture": arch,
            "source": HOME_PAGE_URL,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
