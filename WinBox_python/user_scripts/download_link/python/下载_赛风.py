"""获取赛风 (Psiphon3) 最新版本和 Windows 下载链接。

赛风的下载地址是固定 URL（https://psiphon.ca/psiphon3.exe），
服务器会 302 重定向到带版本号的 CDN 地址（如 psiphon3-1033.exe）。
本脚本用 HEAD 请求跟随重定向获取最终 URL，不下载文件体。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Dict


# ==================== 用户常改配置区 ====================
SOFTWARE_NAME = "赛风"
DOWNLOAD_URL = "https://psiphon.ca/psiphon3.exe"
HOME_PAGE = "https://psiphon.ca/"
# 用浏览器 UA 避免被 psiphon.ca 的 CDN/防护识别为爬虫并断开连接
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
REQUEST_TIMEOUT = 30


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def _build_request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})


def _urlopen_with_fallback(request: urllib.request.Request) -> tuple[object, bool]:
    """用标准 SSL 打开，失败后降级为不验证证书重试一次。"""
    try:
        return urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT), False
    except urllib.error.URLError as err:
        if "CERTIFICATE_VERIFY_FAILED" in str(err):
            context = ssl._create_unverified_context()
            return urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context), True
        raise


def get_download_url() -> tuple[str, bool]:
    """HEAD 请求 + 自动跟随重定向，获取最终下载 URL。

    返回 (final_url, insecure_ssl)，insecure_ssl 表示是否使用了证书降级。
    连接被重置时自动重试最多 2 次。HEAD 被拒绝时降级为 GET。
    """
    # 第一次尝试用 HEAD（不下载文件体）
    for attempt in range(3):
        try:
            response, insecure_ssl = _urlopen_with_fallback(_build_request(DOWNLOAD_URL))
            with response:
                return response.geturl(), insecure_ssl
        except urllib.error.HTTPError as err:
            if err.code == 405 and attempt == 0:
                break  # HEAD 不被允许，降级到 GET
            fail(f"赛风下载地址请求失败：HTTP {err.code}")
        except urllib.error.URLError as err:
            err_str = str(err)
            if "10054" in err_str and attempt < 2:
                continue  # 连接被重置时重试
            fail(f"赛风下载地址请求失败：{err}")

    # HEAD 失败（如 405），改用 GET（会下载文件体，但只在降级时发生）
    for attempt in range(3):
        try:
            req = urllib.request.Request(DOWNLOAD_URL, method="GET", headers={"User-Agent": USER_AGENT})
            response, insecure_ssl = _urlopen_with_fallback(req)
            with response:
                return response.geturl(), insecure_ssl
        except urllib.error.URLError as err:
            err_str = str(err)
            if "10054" in err_str and attempt < 2:
                continue
            fail(f"赛风下载地址请求失败（GET 降级后）：{err}")

    fail("赛风下载地址重试次数超过上限。")


def extract_version_from_url(url: str) -> str:
    """尝试从最终下载 URL 中提取版本号。"""
    filename = url.rsplit("/", 1)[-1]
    match = re.search(r"psiphon3[-_]v?(\d+(?:\.\d+)*)", filename, re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.search(r"psiphon3[-_](.+?)\.exe", filename, re.IGNORECASE)
    if match:
        return match.group(1)
    return "latest"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x86"

    final_url, insecure_ssl = get_download_url()
    filename = final_url.rsplit("/", 1)[-1]
    version = extract_version_from_url(final_url)
    notes = "赛风官网固定直链；官网和旧 Win 工具箱均未提供可比较的版本号，版本显示为 latest。"
    if req_arch != "x86":
        notes += f" 注意：你选择了 {req_arch}，但赛风官方只有 32 位版本，已下载 32 位版本。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": final_url,
            "filename": filename,
            "architecture": "x86",
            "source": DOWNLOAD_URL,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
