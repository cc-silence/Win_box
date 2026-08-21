"""获取 sing-box 内核最新版本和 Windows 压缩包下载链接。

sing-box 是通用代理平台，支持多种协议。本脚本只负责输出下载信息，
WinBox 下载队列会解析标准输出中的 JSON，再交给 aria2 下载。
版本获取使用 GitHub releases/latest 跳转地址，不调用 GitHub API。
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
SOFTWARE_NAME = "sing-box"
GITHUB_OWNER = "SagerNet"
GITHUB_REPO = "sing-box"
RELEASE_LATEST_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
RELEASE_PAGE = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
DOWNLOAD_URL_TEMPLATE = (
    f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/{{tag}}/{{filename}}"
)
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 解析用的 JSON，标准输出只打印 JSON，不混入调试文字。"""

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON 并以非 0 退出码退出。"""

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
    """通过 releases/latest 的 HEAD 跳转获取最新 tag。"""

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
    """去掉 GitHub tag 的 v 前缀，和脚本中构造文件名用的版本号格式统一。

    sing-box 的 tag_name 格式为 v1.8.0，下载文件名使用 1.8.0（无 v）。
    """

    ver = tag_name.strip()
    if ver.lower().startswith("v"):
        ver = ver[1:]
    return ver


def main() -> None:
    """脚本入口：获取最新 Release、匹配资源、输出 JSON。"""

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x64"

    if req_arch not in ("x64", "x86"):
        fail(f"不支持的架构参数：{req_arch}，仅支持 x64 和 x86。")

    tag_name, insecure_ssl = get_latest_tag()
    ver = normalize_version(tag_name)
    arch_suffix = "amd64" if req_arch == "x64" else "386"
    filename = f"sing-box-{ver}-windows-{arch_suffix}.zip"
    download_url = DOWNLOAD_URL_TEMPLATE.format(tag=tag_name, filename=filename)
    notes = f"sing-box GitHub 最新 Release；{req_arch} 版本。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": ver,
            "url": download_url,
            "filename": filename,
            "architecture": req_arch,
            "source": RELEASE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
