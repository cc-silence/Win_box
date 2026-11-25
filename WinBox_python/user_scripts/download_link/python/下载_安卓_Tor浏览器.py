"""获取 Tor Browser 安卓版最新稳定版 APK 下载链接。

来源为 Tor Project 官方安卓下载页；页面同时列出正式版和 alpha 测试版，
脚本只接受纯数字版本，排除 16.0a14 这类测试版。
"""

from __future__ import annotations

import argparse
import re

# 以下工具代码原为共用助手，现已内联到本脚本，改本文件不会影响其他脚本。
import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Iterable, List, Sequence, Tuple

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 WinBox-Download/1.0"
)

REQUEST_TIMEOUT = 25

MAX_RETRIES = 3

# 部分 Windows Python 环境证书链不完整；仅在证书校验失败时降级，正常环境仍走安全校验。
ALLOW_INSECURE_SSL_FALLBACK = True

STABLE_VERSION_RE = re.compile(r"^\d+(?:\.\d+)*$")

class FetchError(RuntimeError):
    """网络请求或页面解析失败，脚本应把它转成 WinBox 可识别的失败 JSON。"""

def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 可解析的 JSON 并结束脚本。"""
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)

def fail(software_name: str, message: str, **extra: object) -> None:
    """统一输出失败 JSON，非零退出码表示本次检测失败。"""
    payload: Dict[str, object] = {"success": False, "name": software_name, "error": message}
    payload.update(extra)
    output_json(payload, 1)

def ssl_note(insecure_ssl: bool) -> str:
    """证书降级时给用户的简短说明。"""
    return " 本机证书链校验失败，本次已按脚本配置降级重试。" if insecure_ssl else ""

def _is_certificate_error(error: BaseException) -> bool:
    """判断是否为 Python 本地证书链校验失败。"""
    return "CERTIFICATE_VERIFY_FAILED" in str(error) or "certificate verify failed" in str(error).lower()

def _is_transient_error(error: BaseException) -> bool:
    """判断是否值得重试的连接类临时错误。"""
    text = str(error)
    return any(
        token in text
        for token in ("10054", "Connection was reset", "Connection reset", "timed out", "WinError 10054")
    )

def fetch(
    url: str,
    method: str = "GET",
    headers: Dict[str, str] | None = None,
    retries: int = MAX_RETRIES,
) -> Tuple[str, Dict[str, str], str, bool]:
    """请求 URL，返回 (最终URL, 响应头, UTF-8正文, 是否证书降级)。

    参数：
        url: 目标地址。
        method: GET 或 HEAD。
        headers: 额外请求头。
        retries: 连接重置等临时错误的最大尝试次数。

    返回值：
        (final_url, response_headers, body_text, insecure_ssl)。

    副作用：访问网络；证书校验失败时按配置降级重试一次；失败抛 FetchError。
    """

    merged_headers = {"User-Agent": USER_AGENT}
    if headers:
        merged_headers.update(headers)

    last_error: BaseException | None = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers=merged_headers, method=method)
            try:
                response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT)
                insecure_ssl = False
            except urllib.error.URLError as error:
                if ALLOW_INSECURE_SSL_FALLBACK and _is_certificate_error(error):
                    context = ssl._create_unverified_context()
                    response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context)
                    insecure_ssl = True
                else:
                    raise

            with response:
                body = response.read().decode("utf-8", errors="replace")
                response_headers = {str(key): str(value) for key, value in response.headers.items()}
                return response.geturl(), response_headers, body, insecure_ssl
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace") if error.fp else ""
            raise FetchError(f"HTTP {error.code}：{url} | {body[:200]}") from error
        except (urllib.error.URLError, OSError) as error:
            last_error = error
            if attempt + 1 < retries and _is_transient_error(error):
                continue
            raise FetchError(f"{type(error).__name__}: {error} | {url}") from error

    raise FetchError(f"请求失败：{last_error} | {url}")

def html_hrefs(body: str) -> List[str]:
    """从 HTML 中取出所有 href，并做 URL 解码，便于匹配资产名。"""
    return [urllib.parse.unquote(value) for value in re.findall(r"href=[\"']([^\"']+)[\"']", body)]

def is_stable_version(value: str) -> bool:
    """版本号是否纯数字点分格式，用来排除 beta、alpha、b 等测试版。"""
    return bool(STABLE_VERSION_RE.fullmatch(value.strip()))

def version_key(value: str) -> Tuple[int, ...]:
    """把点分版本号转成可比较的整数元组。"""
    return tuple(int(part) for part in re.findall(r"\d+", value))

SOFTWARE_NAME = "Tor 浏览器安卓版"
DOWNLOAD_PAGE = "https://download.torproject.org/tor-browser-for-android/?noredirect=1"
SOURCE_PAGE = "https://www.torproject.org/download/#android"
APK_RE = re.compile(r"https://dist\.torproject\.org/torbrowser/([^/]+)/([^\"']+\.apk)$")


def get_latest_apk() -> tuple[str, str, str, bool]:
    """从官方页面挑选最新稳定版 APK，优先 aarch64（arm64-v8a）。"""
    _final_url, _headers, body, insecure_ssl = fetch(DOWNLOAD_PAGE)
    candidates = []
    for href in html_hrefs(body):
        match = APK_RE.search(href)
        if match and is_stable_version(match.group(1)):
            candidates.append((match.group(1), match.group(2), href))
    if not candidates:
        raise FetchError("Tor 官方安卓页面没有找到稳定版 APK 链接。")

    latest = max({item[0] for item in candidates}, key=version_key)
    same_version = [item for item in candidates if item[0] == latest]
    aarch64 = [item for item in same_version if "aarch64" in item[1].lower()]
    chosen = (aarch64 or same_version)[0]
    return latest, chosen[1], chosen[2], insecure_ssl


def main() -> None:
    """脚本入口：输出 Tor 安卓稳定版 APK 信息。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()

    try:
        version, filename, apk_url, insecure_ssl = get_latest_apk()
    except FetchError as error:
        fail(SOFTWARE_NAME, str(error), source=SOURCE_PAGE)

    notes = (
        f"Tor Project 官方安卓下载页，稳定版 {version}；已排除 alpha 测试版；"
        f"APK 架构：arm64-v8a（aarch64）。{ssl_note(insecure_ssl)}"
    )
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": apk_url,
            "filename": filename,
            "architecture": "arm64-v8a",
            "source": SOURCE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
