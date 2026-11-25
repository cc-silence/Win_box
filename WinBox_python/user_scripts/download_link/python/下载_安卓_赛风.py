"""获取赛风（Psiphon）安卓版官方 APK 下载链接。

赛风官网提供固定 APK 直链，脚本用 HEAD 请求校验最终地址和 APK 类型；
官网没有在 URL 中暴露版本号，因此 version 固定为 latest。
"""

from __future__ import annotations

import argparse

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

SOFTWARE_NAME = "赛风安卓版"
DOWNLOAD_URL = "https://psiphon.ca/PsiphonAndroid.apk"
SOURCE_PAGE = "https://psiphon.ca/"


def main() -> None:
    """脚本入口：输出赛风安卓版官方直链信息。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()

    try:
        final_url, raw_headers, _body, insecure_ssl = fetch(DOWNLOAD_URL, method="HEAD")
    except FetchError as error:
        fail(SOFTWARE_NAME, str(error), source=SOURCE_PAGE)

    headers = {str(key).lower(): str(value) for key, value in raw_headers.items()}
    content_type = headers.get("content-type", "")
    if "android.package-archive" not in content_type and "octet-stream" not in content_type:
        fail(
            SOFTWARE_NAME,
            f"官方链接没有返回 APK 类型：Content-Type={content_type or '空'}",
            source=SOURCE_PAGE,
            final_url=final_url,
        )

    filename = final_url.rsplit("/", 1)[-1] or "PsiphonAndroid.apk"
    notes = f"赛风官网固定 APK 直链，已用 HEAD 校验为安卓安装包；官网未公开版本号，version 显示 latest。{ssl_note(insecure_ssl)}"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": "latest",
            "url": final_url,
            "filename": filename,
            "architecture": "universal",
            "source": SOURCE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
