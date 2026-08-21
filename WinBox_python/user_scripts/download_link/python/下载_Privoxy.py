"""获取 Privoxy 最新 Windows 压缩包下载链接。

Privoxy 官方把 Windows 发布包放在 `sf-download-mirror/Win32/` 目录下。
这个脚本只负责抓取目录页，找出最新版本目录，再拼出对应 ZIP 下载链接，
供 WinBox 后续下载队列使用。
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Dict, Iterable, List, Tuple


SOFTWARE_NAME = "Privoxy"
SOURCE_PAGE = "https://www.privoxy.org/sf-download-mirror/Win32/"
DOWNLOAD_HOST = "https://www.privoxy.org/sf-download-mirror/Win32"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 可解析的 JSON，并直接结束脚本。"""

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON，方便 WinBox 直接展示错误原因。"""

    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断 urllib 错误是否属于证书链校验失败。"""

    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def urlopen_with_fallback(request: urllib.request.Request) -> Tuple[http.client.HTTPResponse, bool]:
    """请求网页；如果本机证书链异常，则按脚本配置降级重试。"""

    try:
        response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT)
        return response, False
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace") if error.fp else ""
        fail(f"请求目录页失败：HTTP {error.code} | {body[:200]}", source=SOURCE_PAGE)
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context)
                return response, True
            except urllib.error.HTTPError as fallback_error:
                body = fallback_error.read().decode("utf-8", errors="replace") if fallback_error.fp else ""
                fail(
                    f"请求目录页失败(证书降级后)：HTTP {fallback_error.code} | {body[:200]}",
                    source=SOURCE_PAGE,
                )
            except urllib.error.URLError as fallback_error:
                fail(f"请求目录页失败：{fallback_error}", source=SOURCE_PAGE)
        else:
            fail(f"请求目录页失败：{error}", source=SOURCE_PAGE)


def fetch_html(url: str) -> Tuple[str, bool]:
    """下载指定页面并返回 HTML 文本。"""

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    response, insecure_ssl = urlopen_with_fallback(request)
    charset = response.headers.get_content_charset() or "utf-8"
    return response.read().decode(charset, errors="replace"), insecure_ssl


def parse_version_key(version: str) -> Tuple[int, int, int, int]:
    """把版本号转成可排序的键，支持 4.0.0-1 这类修订号。"""

    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-(\d+))?", version.strip())
    if not match:
        return (0, 0, 0, 0)
    major, minor, patch, revision = match.groups()
    return (int(major), int(minor), int(patch), int(revision or 0))


def extract_versions(html: str) -> List[str]:
    """从目录页中提取所有版本目录名。"""

    pattern = re.compile(r'href="(\d+\.\d+\.\d+(?:-\d+)?)/"')
    versions: List[str] = []
    seen = set()
    for match in pattern.finditer(html):
        version = match.group(1).strip()
        if version and version not in seen:
            seen.add(version)
            versions.append(version)
    return versions


def choose_latest_version(versions: Iterable[str]) -> str:
    """从版本列表中选择最新一个目录名。"""

    version_list = list(versions)
    if not version_list:
        fail("没有在 Privoxy 目录页中找到版本目录。", source=SOURCE_PAGE)
    return max(version_list, key=parse_version_key)


def main() -> None:
    """脚本入口：抓取目录页、挑选最新版本、输出下载 JSON。"""

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x64"

    if req_arch not in ("x64", "x86"):
        fail(f"不支持的架构参数：{req_arch}，仅支持 x64 和 x86。")

    html, insecure_ssl = fetch_html(SOURCE_PAGE)
    latest_version = choose_latest_version(extract_versions(html))
    filename = f"privoxy_{latest_version}.zip"
    download_url = f"{DOWNLOAD_HOST}/{latest_version}/{filename}"

    notes = "Privoxy 官方 Win32 便携压缩包；解压后可直接使用。"
    if req_arch != "x86":
        notes += " Windows 目录为 Win32 包，x64 和 x86 都可以用同一份文件。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"

    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": latest_version,
            "url": download_url,
            "filename": filename,
            "architecture": "x86",
            "source": SOURCE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
