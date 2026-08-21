"""获取迷雾通（Geph）最新 Windows 安装包下载链接。

迷雾通官网 geph.io 首页 HTML 中嵌入了最新版本的下载链接，格式为：
  https://dl.geph.io/geph-releases/windows-stable/{版本号}/geph-windows-setup.exe
本脚本爬取官网首页提取版本号，输出给 WinBox 下载队列。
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


SOFTWARE_NAME = "迷雾通"
HOME_PAGE = "https://geph.io/zhs/"
DOWNLOAD_HOST = "https://dl.geph.io"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True

def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 可解析的 JSON。

    参数：
        payload: 输出内容。
        exit_code: 进程退出码。
    返回值：
        无。会直接结束当前进程。
    副作用：
        打印 JSON 到标准输出。
    """

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON。

    参数：
        message: 普通用户可理解的失败原因。
        extra: 附加排查信息。
    返回值：
        无。会使用非 0 退出码结束脚本。
    副作用：
        输出失败 JSON。
    """

    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断 urllib 错误是否属于本机证书链校验失败。"""

    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def _urlopen_with_redirect(
    url: str,
    insecure: bool = False,
    max_redirects: int = 10,
) -> Tuple[http.client.HTTPResponse, bool]:
    """手动跟进 3xx 重定向直到最终响应，支持 301/302/303/307/308。

    Python 旧版本 urllib 默认不支持 308 自动重定向（HTTPRedirectHandler
    没有 http_error_308 方法）。此处手动实现重定向循环，确保所有 3xx 码正确处理。

    参数：
        url: 请求地址。
        insecure: 是否使用未验证的 SSL 上下文（证书降级）。
        max_redirects: 最大重定向次数，防止循环。
    返回值：
        (response, insecure_used)。
    副作用：
        访问网络；超限或失败时输出 JSON 并结束脚本。
    """

    current = url
    seen: set = set()
    redirect_codes = {301, 302, 303, 307, 308}
    for _ in range(max_redirects):
        if current in seen:
            fail(f"请求首页失败：重定向循环 {current}", source=HOME_PAGE)
        seen.add(current)
        req = urllib.request.Request(current, headers={"User-Agent": USER_AGENT})
        try:
            ctx = ssl._create_unverified_context() if insecure else None
            response = urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT, context=ctx)
            return response, insecure
        except urllib.error.HTTPError as err:
            if err.code not in redirect_codes:
                body = err.read().decode("utf-8", errors="replace") if err.fp else ""
                fail(f"请求首页失败：HTTP {err.code} | {body[:200]}", source=HOME_PAGE, url=current)
            location = err.headers.get("Location")
            if not location:
                fail(f"请求首页失败：HTTP {err.code} 未返回重定向地址", source=HOME_PAGE, url=current)
            current = urllib.request.urljoin(current, location)
        except urllib.error.URLError as err:
            if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(err) and not insecure:
                return _urlopen_with_redirect(url, insecure=True, max_redirects=max_redirects)
            fail(f"请求首页失败：{err}", source=HOME_PAGE, url=current)
    fail(f"请求首页失败：超过 {max_redirects} 次重定向上限", source=HOME_PAGE, url=current)


def fetch_homepage() -> Tuple[str, bool]:
    """下载迷雾通首页 HTML，返回 (文本, 是否使用了证书降级)。

    手动跟进 3xx 重定向（包括 308），获取最终首页 HTML。
    """

    response, insecure_ssl = _urlopen_with_redirect(HOME_PAGE)
    charset = response.headers.get_content_charset() or "utf-8"
    return response.read().decode(charset, errors="replace"), insecure_ssl


def find_latest_download(html: str) -> Dict[str, str]:
    """从首页 HTML 中解析最新版本的安装包下载链接。

    返回值：
        {"version": "版本号", "url": "完整下载URL", "filename": "文件名"}
    副作用：
        未找到匹配时输出错误 JSON 并结束脚本。
    """

    pattern = re.compile(
        r"https://dl\.geph\.io/geph-releases/windows-stable/([^/\"\s]+)/geph-windows-setup\.exe"
    )
    matches = list(pattern.finditer(html))
    if not matches:
        fail(
            "没有在首页找到迷雾通下载链接。",
            pattern=pattern.pattern,
            source=HOME_PAGE,
        )
    match = matches[-1]
    version = match.group(1)
    url = match.group(0)
    filename = url.rsplit("/", 1)[-1]
    return {"version": version, "url": url, "filename": filename}


def main() -> None:
    """脚本入口：获取首页、提取下载链接、输出 JSON。

    支持 --arch 参数（迷雾通安装器不区分架构，标注仅供参考）。
    """

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x64"

    html, insecure_ssl = fetch_homepage()
    download = find_latest_download(html)

    notes = "迷雾通官网直链；从首页 HTML 中解析最新版本下载地址。"
    if req_arch != "x64":
        notes += f" 你选择了 {req_arch}，但迷雾通安装器不区分架构，已下载 x64 版本。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": download["version"],
            "url": download["url"],
            "filename": download["filename"],
            "architecture": "x64",
            "source": HOME_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
