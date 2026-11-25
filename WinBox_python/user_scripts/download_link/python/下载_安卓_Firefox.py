"""获取 Firefox 安卓版（Fenix）最新稳定版 APK 下载链接。

来源为 Mozilla 官方 FTP，按目录版本号选最新纯数字稳定版；
带 beta、a、b 后缀的测试版会被排除。脚本只输出 WinBox 要的 JSON，不下载文件。
"""

from __future__ import annotations

import argparse
import re
from urllib.parse import urljoin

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

def latest_version(values: Iterable[str]) -> str:
    """从版本号集合中选出数值最大的纯数字稳定版。"""
    candidates = [value.strip() for value in values if is_stable_version(value)]
    if not candidates:
        raise FetchError("页面中没有找到纯数字稳定版本号。")
    return max(candidates, key=version_key)

SOFTWARE_NAME = "Firefox 安卓版"
RELEASES_URL = "https://ftp.mozilla.org/pub/fenix/releases/"
SOURCE_PAGE = "https://ftp.mozilla.org/pub/fenix/releases/"


def get_latest_version() -> tuple[str, bool]:
    """读取 Mozilla FTP 目录，返回最新稳定版本号和是否证书降级。"""
    _final_url, _headers, body, insecure_ssl = fetch(RELEASES_URL)
    versions = re.findall(r"href=\"/pub/fenix/releases/([^/]+)/\"", body)
    return latest_version(versions), insecure_ssl


def get_apk(version: str) -> tuple[str, str, str, bool]:
    """在指定版本目录里找通用版 APK；没有通用版时退回 arm64 版。"""
    android_url = f"{RELEASES_URL}{version}/android/"
    _final_url, _headers, body, insecure_ssl = fetch(android_url)
    folders = re.findall(
        rf"href=\"/pub/fenix/releases/{re.escape(version)}/android/([^/]+/)\"", body
    )

    universal_folder = f"fenix-{version}-android/"
    arm64_folder = f"fenix-{version}-android-arm64-v8a/"
    if universal_folder in folders:
        folder, architecture = universal_folder, "universal"
    elif arm64_folder in folders:
        folder, architecture = arm64_folder, "arm64-v8a"
    else:
        raise FetchError(f"Mozilla FTP 中没有 {version} 的通用版或 arm64 目录。")

    _final_url, _headers, folder_body, folder_insecure = fetch(android_url + folder)
    apks = [urljoin("https://ftp.mozilla.org", href) for href in html_hrefs(folder_body)]
    apks = [url for url in apks if url.lower().endswith(".apk")]
    if not apks:
        raise FetchError(f"Mozilla FTP 目录 {folder} 中没有 APK 文件。")

    universal_apks = [url for url in apks if "universal" in url.lower()]
    apk_url = universal_apks[0] if universal_apks else apks[0]
    return apk_url, apk_url.rsplit("/", 1)[-1], architecture, insecure_ssl or folder_insecure


def main() -> None:
    """脚本入口：输出最新稳定版 Firefox 安卓 APK 信息。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()

    try:
        version, version_insecure = get_latest_version()
        apk_url, filename, architecture, apk_insecure = get_apk(version)
    except FetchError as error:
        fail(SOFTWARE_NAME, str(error), source=SOURCE_PAGE)

    notes = (
        f"Mozilla 官方 FTP，Fenix {version} 稳定版；已排除 beta 和带 b 的测试版；"
        f"APK 架构：{architecture}。{ssl_note(version_insecure or apk_insecure)}"
    )
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": apk_url,
            "filename": filename,
            "architecture": architecture,
            "source": SOURCE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
