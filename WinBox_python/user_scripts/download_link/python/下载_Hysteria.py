"""获取 Hysteria 最新版本和 Windows 可执行文件下载链接。

这个脚本只负责向 WinBox 输出下载信息 JSON，不直接下载文件。
Hysteria 的 GitHub tag 带 app/ 前缀（如 app/v2.12.1），下载的是单个
exe 文件（hysteria-windows-amd64.exe / hysteria-windows-386.exe），无需解压。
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
SOFTWARE_NAME = "Hysteria 内核"
GITHUB_OWNER = "apernet"
GITHUB_REPO = "hysteria"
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
    """输出 WinBox 可解析的 JSON。

    参数：
        payload: 要输出的 JSON 对象。
        exit_code: 进程退出码，0 表示成功，非 0 表示脚本失败。
    返回值：
        无。函数会直接结束当前进程。
    副作用：
        向标准输出打印 JSON，并结束脚本进程。
    """

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON。

    参数：
        message: 给 WinBox 和用户看的错误原因。
        extra: 附加排查字段，例如 source、pattern、available_assets。
    返回值：
        无。函数会用非 0 退出码结束脚本。
    副作用：
        向标准输出打印失败 JSON。
    """

    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断 urllib 错误是否属于本机证书链校验失败。"""

    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def urlopen_with_fallback(
    request: urllib.request.Request,
) -> Tuple[http.client.HTTPResponse, bool]:
    """发送网络请求，在证书校验失败时自动降级重试。

    参数：
        request: urllib 请求对象。
    返回值：
        (response, insecure_ssl)。insecure_ssl 为 True 表示本机证书链失败后降级重试成功。
    副作用：
        会访问网络；失败时直接输出 JSON 并退出脚本。
    """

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
    """通过 releases/latest 跳转 URL 获取最新 tag。

    访问 GitHub 页面跳转地址，不调用 API，因此不会遇到 API rate limit。
    Hysteria 的 tag 带 app/ 前缀（如 app/v2.12.1），所以不能用只匹配
    单段的 [^/]+，必须允许 tag 内包含斜杠。
    返回值：(tag_name, insecure_ssl)。
    """

    request = urllib.request.Request(
        RELEASE_LATEST_URL,
        headers={"User-Agent": USER_AGENT},
        method="HEAD",
    )
    response, insecure_ssl = urlopen_with_fallback(request)
    final_url = response.geturl()
    match = re.search(r"/releases/tag/(.+?)/?$", final_url)
    if not match:
        fail(
            "releases/latest 跳转地址不包含版本号信息。",
            final_url=final_url,
            source=RELEASE_LATEST_URL,
        )
    tag = match.group(1).strip()
    if not tag:
        fail("提取到的版本号为空。", final_url=final_url, source=RELEASE_LATEST_URL)
    return tag, insecure_ssl


def normalize_version(tag_name: str) -> str:
    """把 GitHub tag 里的 app/ 前缀和 v 前缀去掉。

    Hysteria GitHub tag 是 app/v2.12.1，hysteria.exe version 输出 2.12.1。
    返回不带前缀的版本号，方便和本地版本、版本比较逻辑统一。
    """

    ver = tag_name.strip()
    ver = re.sub(r"^app/", "", ver, flags=re.IGNORECASE)
    if ver.lower().startswith("v"):
        ver = ver[1:]
    return ver


def main() -> None:
    """脚本入口。

    支持 --arch x64/x86，不传时默认 x64。只输出 JSON，不写配置、不下载文件。
    """

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x64"

    if req_arch not in ("x64", "x86"):
        fail(f"不支持的架构参数：{req_arch}，仅支持 x64 和 x86。")

    tag_name, insecure_ssl = get_latest_tag()
    arch_name = "amd64" if req_arch == "x64" else "386"
    filename = f"hysteria-windows-{arch_name}.exe"
    download_url = DOWNLOAD_URL_TEMPLATE.format(tag=tag_name, filename=filename)
    version = normalize_version(tag_name)
    notes = f"Hysteria GitHub 最新 Release；{req_arch} 版本，下载后直接是可执行文件，无需解压。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": download_url,
            "filename": filename,
            "architecture": req_arch,
            "source": RELEASE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
