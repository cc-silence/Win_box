"""获取 VeraCrypt 最新版本和 Windows 安装包下载链接。

这个脚本只负责向 WinBox 输出下载信息 JSON，不直接下载文件。
WinBox 后续会把 JSON 中的 URL 交给下载引擎处理。
VeraCrypt 不在 GitHub 发布，而是在 launchpad.net 托管。
从官网下载页解析最新版本号，拼接 launchpad.net 直链。
"""

from __future__ import annotations

import http.client
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Dict, Tuple


# ==================== 用户常改配置区 ====================
SOFTWARE_NAME = "VeraCrypt"
DOWNLOAD_PAGE = "https://www.veracrypt.fr/en/Downloads.html"
# Windows EXE 安装包 URL 模板，{version} 占位符在运行时替换。
# 文件名含空格，需要用 %20 编码。
DOWNLOAD_URL_TEMPLATE = (
    "https://launchpad.net/veracrypt/trunk/{version}/+download/"
    "VeraCrypt%20Setup%20{version}.exe"
)
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
# 有些 Windows Python 环境证书链不完整，只在证书校验失败时降级重试。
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
        extra: 附加排查字段，例如 source、pattern。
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
        fail(f"下载页面请求失败：HTTP {error.code} | {body[:200]}", source=DOWNLOAD_PAGE)
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context)
                return response, True
            except urllib.error.HTTPError as fallback_error:
                body = fallback_error.read().decode("utf-8", errors="replace") if fallback_error.fp else ""
                fail(
                    f"下载页面请求失败(证书降级后)：HTTP {fallback_error.code} | {body[:200]}",
                    source=DOWNLOAD_PAGE,
                )
            except urllib.error.URLError as fallback_error:
                fail(f"下载页面请求失败：{fallback_error}", source=DOWNLOAD_PAGE)
        else:
            fail(f"下载页面请求失败：{error}", source=DOWNLOAD_PAGE)


def fetch_page_version() -> Tuple[str, bool]:
    """从 VeraCrypt 官网下载页获取最新版本号。

    官网 Downloads.html 的标题格式为：
        Latest Stable Release - 1.26.29 (Tuesday June 9th, 2026)
    从标题中用正则提取版本号。
    返回值：(version, insecure_ssl)
    """
    request = urllib.request.Request(DOWNLOAD_PAGE, headers={"User-Agent": USER_AGENT})
    response, insecure_ssl = urlopen_with_fallback(request)
    try:
        html = response.read().decode("utf-8", errors="replace")
    finally:
        response.close()

    # 匹配标题中的版本号，例如 "Latest Stable Release - 1.26.29"
    match = re.search(r"Latest\s+Stable\s+Release\s*-\s*(\d+(?:\.\d+)+)", html, re.IGNORECASE)
    if not match:
        fail(
            "无法从下载页面提取版本号，页面标题格式可能已改变。",
            source=DOWNLOAD_PAGE,
        )
    version = match.group(1).strip()
    if not version:
        fail("提取到的版本号为空。", source=DOWNLOAD_PAGE)
    return version, insecure_ssl


def main() -> None:
    """脚本入口。

    解析 VeraCrypt 官网最新版本号，拼接 Windows EXE 安装包下载链接，
    输出 JSON 给 WinBox 下载引擎。
    """
    version, insecure_ssl = fetch_page_version()
    download_url = DOWNLOAD_URL_TEMPLATE.format(version=version)
    filename = f"VeraCrypt_Setup_{version}.exe"
    notes = "VeraCrypt 官网 launchpad.net 直链，Windows EXE 安装包（自动适配 x64/x86）。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": download_url,
            "filename": filename,
            "architecture": "universal",
            "source": DOWNLOAD_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
