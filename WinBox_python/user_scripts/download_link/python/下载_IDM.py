"""获取 Internet Download Manager 最新版本和 Windows 安装包下载链接。

这个脚本只负责查询下载信息，并把结果以 JSON 输出给 WinBox。
真正的下载、安装和更新后处理由 WinBox 的下载队列和更新方案执行。

IDM 官网下载页结构简单：页面中有一个指向
https://download.internetdownloadmanager.com/idman{版本}.exe 的直链，
版本号直接嵌在文件名中。脚本解析该链接并提取版本。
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


# ==================== 配置区 ====================
SOFTWARE_NAME = "IDM"
DOWNLOAD_PAGE_URL = "https://www.internetdownloadmanager.com/download.html"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True


class LinkParser(HTMLParser):
    """提取页面中所有 a 标签的 href 链接。"""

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
    """向 WinBox 输出标准 JSON，避免混入调试文字导致解析失败。"""
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败结果，并使用非 0 退出码告诉 WinBox 查询失败。"""
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断 urllib 错误是否属于本机证书链校验失败。"""
    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def _fetch_with_current_channel(url: str, timeout: int, context: ssl.SSLContext | None = None) -> str:
    """使用 WinBox 已注入的当前网络通道获取页面内容。

    参数 url 是 IDM 下载页地址，timeout 是超时秒数，context 可用于证书校验降级。
    返回值是已按响应字符集解码的页面文本。
    副作用：发起网络请求，但不会修改代理环境变量；因此会遵循 ScriptRunner
    设置的 WinBox 代理、系统代理或清代理直连通道。
    """

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def fetch_text(url: str) -> tuple[str, bool]:
    """下载页面文本并遵循 WinBox 当前网络通道。

    返回值是 (页面文本, 是否忽略证书校验)。标准请求失败且确认为本机证书链
    问题时，才在同一个代理/直连通道下执行一次忽略证书校验的重试。
    """

    try:
        return _fetch_with_current_channel(url, REQUEST_TIMEOUT), False
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                return _fetch_with_current_channel(url, REQUEST_TIMEOUT, context), True
            except urllib.error.URLError as fallback_error:
                fail(f"请求 IDM 下载页面失败：{fallback_error}")
        fail(f"请求 IDM 下载页面失败：{error}")


def version_from_filename(filename: str) -> str:
    """从 IDM 文件名提取版本号，例如 idman643build5.exe → 6.43.5。

    IDM 文件名格式：idman{主版本}{副版本}build{构建号}.exe
    例如 idman643build5.exe → 6.43.5
    例如 idman642build17.exe → 6.42.17

    本地版本从 EXE 文件版本资源读取，格式为 x.y.z.w（如 6.43.5.2）。
    下载脚本输出 x.y.z 格式（第四段默认 0），确保版本比较兼容。
    """
    match = re.search(r"idman(\d)(\d+)build(\d+)", filename, re.IGNORECASE)
    if match:
        major = match.group(1)
        minor = match.group(2)
        build = match.group(3)
        return f"{major}.{minor}.{build}"
    # 退化：尝试提取常见版本格式
    match = re.search(r"(\d+(?:\.\d+){1,3})", filename)
    return match.group(1) if match else "unknown"


def find_download_url(html: str) -> str:
    """从下载页面 HTML 中提取 IDM 安装包直链。

    IDM 下载页的链接格式固定为：
    https://download.internetdownloadmanager.com/idman{版本}.exe
    """
    parser = LinkParser()
    parser.feed(html)
    for href in parser.links:
        lower = href.lower()
        if "download.internetdownloadmanager.com" in lower and lower.endswith(".exe"):
            return href
    fail("未在 IDM 下载页面找到安装包链接。")


def main() -> None:
    """脚本入口：解析下载页面、提取链接和版本。"""
    html, insecure_ssl = fetch_text(DOWNLOAD_PAGE_URL)
    download_url = find_download_url(html)
    filename = download_url.rsplit("/", 1)[-1].split("?", 1)[0]
    version = version_from_filename(filename)

    notes = "IDM 官网直链，30 天试用版。"
    if insecure_ssl:
        notes += " 本机证书链校验失败，已降级重试。"

    output_json({
        "success": True,
        "name": SOFTWARE_NAME,
        "version": version,
        "url": download_url,
        "filename": filename,
        "architecture": "x86",
        "source": DOWNLOAD_PAGE_URL,
        "notes": notes,
    })


if __name__ == "__main__":
    main()
