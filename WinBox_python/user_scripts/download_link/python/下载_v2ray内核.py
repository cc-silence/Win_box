"""获取 V2Ray 内核最新版本和 Windows 压缩包下载链接。

这个脚本是 WinBox 下载项的示例脚本，只负责输出下载信息，不负责真正下载文件。
后续 WinBox 下载队列会读取标准输出里的 JSON，再交给 aria2 或其他下载器处理。
版本获取使用 GitHub releases/latest 跳转地址，不调用 GitHub API，避免 API 限流。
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


# ==================== 用户常改配置区 ====================
# 下载其他 GitHub Release 软件时，通常只需要修改这一段：
# 1. SOFTWARE_NAME：软件显示名称。
# 2. GITHUB_OWNER / GITHUB_REPO：GitHub 仓库。
# 3. ASSET_PATTERN_x64 / ASSET_PATTERN_x86：需要下载的资源文件名规则。
SOFTWARE_NAME = "V2Ray 内核"
GITHUB_OWNER = "v2fly"
GITHUB_REPO = "v2ray-core"
RELEASE_LATEST_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
RELEASE_PAGE = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
DOWNLOAD_URL_TEMPLATE = (
    f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/{{tag}}/{{filename}}"
)
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
# 有些 Windows Python 环境的 OpenSSL 证书链不完整，会导致 GitHub API 请求失败。
# True 表示只在"证书校验失败"时降级重试；正常网络仍然优先使用安全校验。
ALLOW_INSECURE_SSL_FALLBACK = True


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


def urlopen_with_fallback(request: urllib.request.Request) -> Tuple[http.client.HTTPResponse, bool]:
    """请求 releases/latest 跳转地址，并在本机证书链失败时降级重试。"""

    try:
        response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT)
        return response, False
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace") if error.fp else ""
        fail(f"releases/latest 跳转请求失败：HTTP {error.code} | {body[:200]}", source=RELEASE_LATEST_URL)
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context)
                return response, True
            except urllib.error.HTTPError as fallback_error:
                body = fallback_error.read().decode("utf-8", errors="replace") if fallback_error.fp else ""
                fail(
                    f"releases/latest 跳转请求失败(证书降级后)：HTTP {fallback_error.code} | {body[:200]}",
                    source=RELEASE_LATEST_URL,
                )
            except urllib.error.URLError as fallback_error:
                fail(f"releases/latest 跳转请求失败：{fallback_error}", source=RELEASE_LATEST_URL)
        else:
            fail(f"releases/latest 跳转请求失败：{error}", source=RELEASE_LATEST_URL)


def get_latest_tag() -> Tuple[str, bool]:
    """通过 releases/latest 跳转 URL 获取最新 tag，不调用 GitHub API。"""

    request = urllib.request.Request(
        RELEASE_LATEST_URL,
        headers={"User-Agent": USER_AGENT},
        method="HEAD",
    )
    response, insecure_ssl = urlopen_with_fallback(request)
    final_url = response.geturl()
    match = re.search(r"/releases/tag/([^/]+?)/?$", final_url)
    if not match:
        fail("releases/latest 跳转地址不包含版本号信息。", final_url=final_url, source=RELEASE_LATEST_URL)
    tag = match.group(1).strip()
    if not tag:
        fail("提取到的版本号为空。", final_url=final_url, source=RELEASE_LATEST_URL)
    return tag, insecure_ssl


def normalize_version(tag_name: str) -> str:
    """去掉 GitHub tag 的 v 前缀，和 exe 输出版本格式统一。

    v2ray.exe version 输出 v5.xx.x，GitHub tag_name 输出 v5.xx.x。
    去掉 v 前缀后两边才能比较。
    """

    ver = tag_name.strip()
    if ver.lower().startswith("v"):
        ver = ver[1:]
    return ver


def main() -> None:
    """脚本入口：获取最新 Release、匹配资源、输出 JSON。

    支持 --arch 参数指定架构（x64/x86），不传则默认 x64。
    """

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x64"

    if req_arch not in ("x64", "x86"):
        fail(f"不支持的架构参数：{req_arch}，仅支持 x64 和 x86。")

    tag_name, insecure_ssl = get_latest_tag()
    filename = "v2ray-windows-64.zip" if req_arch == "x64" else "v2ray-windows-32.zip"
    download_url = DOWNLOAD_URL_TEMPLATE.format(tag=tag_name, filename=filename)
    notes = f"V2Ray 内核 GitHub 最新 Release；{req_arch} 版本。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": normalize_version(tag_name),
            "url": download_url,
            "filename": filename,
            "architecture": req_arch,
            "source": RELEASE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
