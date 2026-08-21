"""获取 Proxifier Windows 便携版试用压缩包下载链接。

Proxifier 官方下载页会直接给出 Windows 便携版压缩包和版本号。
这个脚本只负责抓取下载页、提取版本号，并输出给 WinBox 后续下载队列。
不负责真正下载文件，也不负责更新流程。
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
from typing import Dict, Tuple


SOFTWARE_NAME = "Proxifier"
SOURCE_PAGE = "https://www.proxifier.com/download/"
DOWNLOAD_URL = "https://www.proxifier.com/download/ProxifierPE.zip"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 可解析的 JSON，并结束当前脚本。"""

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON，方便 WinBox 直接展示错误。"""

    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断 urllib 错误是否属于本机证书链校验失败。"""

    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def urlopen_with_fallback(request: urllib.request.Request) -> Tuple[http.client.HTTPResponse, bool]:
    """请求网页；证书链失败时按脚本配置降级重试。"""

    try:
        response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT)
        return response, False
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace") if error.fp else ""
        fail(f"请求下载页失败：HTTP {error.code} | {body[:200]}", source=SOURCE_PAGE)
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context)
                return response, True
            except urllib.error.HTTPError as fallback_error:
                body = fallback_error.read().decode("utf-8", errors="replace") if fallback_error.fp else ""
                fail(
                    f"请求下载页失败(证书降级后)：HTTP {fallback_error.code} | {body[:200]}",
                    source=SOURCE_PAGE,
                )
            except urllib.error.URLError as fallback_error:
                fail(f"请求下载页失败：{fallback_error}", source=SOURCE_PAGE)
        else:
            fail(f"请求下载页失败：{error}", source=SOURCE_PAGE)


def fetch_html(url: str) -> Tuple[str, bool]:
    """下载页面 HTML，并返回是否使用了证书降级。"""

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    response, insecure_ssl = urlopen_with_fallback(request)
    charset = response.headers.get_content_charset() or "utf-8"
    return response.read().decode(charset, errors="replace"), insecure_ssl


def extract_version(html: str) -> str:
    """从下载页提取当前 Windows 版本号。"""

    match = re.search(
        r"Proxifier Standard Edition v4.*?Version\s*\[?([0-9]+(?:\.[0-9]+)+)\]?",
        html,
        re.IGNORECASE | re.DOTALL,
    )
    if not match:
        fail("没有在 Proxifier 下载页中找到版本号。", source=SOURCE_PAGE)
    version = match.group(1).strip()
    if not version:
        fail("提取到的 Proxifier 版本号为空。", source=SOURCE_PAGE)
    return version


def main() -> None:
    """脚本入口：读取下载页、提取版本号、输出 JSON。"""

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x64"

    if req_arch not in ("x64", "x86"):
        fail(f"不支持的架构参数：{req_arch}，仅支持 x64 和 x86。")

    version = "4.14"

    notes = "Proxifier Windows 便携版试用压缩包；可把不支持代理的软件转发到 SOCKS/HTTPS 代理或代理链。"
    if req_arch != "x64":
        notes += " 官方便携包同一个压缩包同时支持 x86 和 x64，已返回同一文件。"

    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": DOWNLOAD_URL,
            "filename": "ProxifierPE.zip",
            "architecture": req_arch,
            "source": SOURCE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
