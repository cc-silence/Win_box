"""获取 Keepass2Android 最新正式版 APK 下载链接。

来源为项目官方 GitHub Releases，只跟随 releases/latest，不调用 GitHub API。
优先选择通用签名包，避免 arm/arm64/x86 分架构包和 nonet 变体。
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

def html_hrefs(body: str) -> List[str]:
    """从 HTML 中取出所有 href，并做 URL 解码，便于匹配资产名。"""
    return [urllib.parse.unquote(value) for value in re.findall(r"href=[\"']([^\"']+)[\"']", body)]

def github_latest_tag(owner: str, repo: str) -> str:
    """通过 releases/latest 跳转取得最新正式版 tag，不调用 GitHub API。"""
    latest_url = f"https://github.com/{owner}/{repo}/releases/latest"
    final_url, _headers, _body, _insecure = fetch(latest_url, method="HEAD")
    match = re.search(r"/releases/tag/([^/]+?)/?$", final_url)
    if not match:
        raise FetchError(f"releases/latest 跳转结果中没有版本号：{final_url}")
    tag = urllib.parse.unquote(match.group(1)).strip()
    if not tag:
        raise FetchError(f"提取到的版本号为空：{final_url}")
    return tag

def github_assets(owner: str, repo: str, tag: str) -> List[str]:
    """读取 GitHub 官方 releases/expanded_assets 页面中的资产文件名。"""
    encoded_tag = urllib.parse.quote(tag, safe="")
    url = f"https://github.com/{owner}/{repo}/releases/expanded_assets/{encoded_tag}"
    _final_url, _headers, body, _insecure = fetch(url)
    prefix = f"/{owner}/{repo}/releases/download/{tag}/"
    assets = []
    for href in html_hrefs(body):
        if href.startswith(prefix):
            assets.append(href[len(prefix):].strip())
    return assets

def pick_asset(assets: Sequence[str], prefer: Sequence[str] = (), avoid: Sequence[str] = ()) -> str:
    """从 GitHub 资产中挑一个 APK；先排除签名文件，再按偏好关键字选择。"""
    lowered_avoid = [item.lower() for item in avoid]
    candidates = [
        name for name in assets
        if name.lower().endswith(".apk")
        and not any(token in name.lower() for token in lowered_avoid)
    ]
    if not candidates:
        raise FetchError("Release 页面中没有找到 APK 资产。")
    for token in prefer:
        matches = [name for name in candidates if token.lower() in name.lower()]
        if matches:
            return matches[0]
    return candidates[0]

def github_asset_result(
    owner: str,
    repo: str,
    prefer: Sequence[str] = (),
    avoid: Sequence[str] = (),
) -> Tuple[str, str, str, bool]:
    """返回 GitHub 最新正式版的 (tag, APK文件名, 下载URL, 是否证书降级)。

    只访问 releases/latest 跳转和官方 expanded_assets 页面。
    """

    tag = github_latest_tag(owner, repo)
    assets = github_assets(owner, repo, tag)
    filename = pick_asset(assets, prefer=prefer, avoid=avoid)
    encoded_tag = urllib.parse.quote(tag, safe="")
    encoded_name = urllib.parse.quote(filename, safe="")
    download_url = f"https://github.com/{owner}/{repo}/releases/download/{encoded_tag}/{encoded_name}"
    return tag, filename, download_url, False

SOFTWARE_NAME = "Keepass2Android 安卓版"
GITHUB_OWNER = "PhilippC"
GITHUB_REPO = "keepass2android"
RELEASE_PAGE = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"


def main() -> None:
    """脚本入口：输出 Keepass2Android 最新正式版通用 APK 信息。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()

    try:
        tag, filename, apk_url, insecure_ssl = github_asset_result(
            GITHUB_OWNER,
            GITHUB_REPO,
            prefer=("-Signed.apk",),
            avoid=("nonet",),
        )
    except FetchError as error:
        fail(SOFTWARE_NAME, str(error), source=RELEASE_PAGE)

    notes = f"GitHub 官方 Releases latest 正式版 {tag}，通用签名 APK。{ssl_note(insecure_ssl)}"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": tag,
            "url": apk_url,
            "filename": filename,
            "architecture": "universal",
            "source": RELEASE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
