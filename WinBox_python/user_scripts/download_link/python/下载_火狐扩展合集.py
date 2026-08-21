"""获取火狐浏览器扩展合集下载链接。

这个脚本一次性获取所有扩展的最新 .xpi 文件下载链接，通过 downloads 列表
输出给 WinBox 下载页面处理，不再需要逐个添加。

每个扩展从 addons.mozilla.org 对应页面提取最新版本的 .xpi 下载链接。

扩展列表：
  1. 隐私保护扩展 Privacy Badger    — 阻止追踪器
  2. 广告过滤扩展 uBlock Origin    — 广告过滤
  3. 脚本白名单扩展 NoScript       — 脚本白名单控制
  4. 网页整页保存扩展 Single File   — 保存完整网页为单文件
  5. UA 切换扩展 User-Agent Switcher — 切换 UA 字符串
  6. FDM 扩展 Free Download Manager — Free Download Manager 集成
  7. IDM 扩展 Internet Download Manager — Internet Download Manager 集成
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Dict, List, Tuple


# ==================== 配置区 ====================
SOFTWARE_NAME = "火狐扩展合集"
ADDON_HOST = "https://addons.mozilla.org/zh-TW/firefox/addon/"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True

# 扩展列表：(页面 slug, 显示名称)
EXTENSIONS: List[Tuple[str, str]] = [
    ("privacy-badger17", "隐私保护扩展 Privacy Badger"),
    ("ublock-origin", "广告过滤扩展 uBlock Origin"),
    ("noscript", "脚本白名单扩展 NoScript"),
    ("single-file", "网页整页保存扩展 Single File"),
    ("user-agent-string-switcher", "UA 切换扩展 User-Agent Switcher"),
    ("free-download-manager-addon", "FDM 扩展 Free Download Manager"),
    ("tonec-idm-integration-module", "IDM 扩展 Internet Download Manager"),
]

# 从文件名中提取版本号的正则
_VERSION_RE = re.compile(r"[-](\d+(?:[.]\d+)+(?:beta\d*|rc\d*)?)")


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """向 WinBox 输出标准 JSON，避免混入调试文字导致解析失败。"""
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败结果，并使用非 0 退出码告诉 WinBox 查询失败。"""
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断 urllib 错误是否属于本机证书链校验失败。"""
    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def fetch_text(url: str) -> str:
    """下载页面并返回 HTML 文本。"""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            return response.read().decode(charset, errors="replace")
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as response:
                    charset = response.headers.get_content_charset() or "utf-8"
                    return response.read().decode(charset, errors="replace")
            except urllib.error.URLError as fallback_error:
                raise  # 兜底也失败，交给外层处理
        raise


def extract_xpi_url(html: str, slug: str) -> Tuple[str, str]:
    """从 AMO 扩展页面 HTML 中提取 .xpi 下载链接和文件名。

    返回 (url, filename) 元组；解析不到时抛出异常。
    AMO 页面中 .xpi 链接格式示例：
      https://addons.mozilla.org/firefox/downloads/file/4123456/privacy_badger-2024.1.21.xpi
    """
    # 查找包含 addons.mozilla.org/firefox/downloads/file/ 的 .xpi 链接
    pattern = re.compile(
        r'https://addons\.mozilla\.org/firefox/downloads/file/\d+/[^"\'<>]+\.xpi',
        re.IGNORECASE,
    )
    match = pattern.search(html)
    if not match:
        raise ValueError(f"无法在 {slug} 页面中找到 .xpi 下载链接")

    url = match.group(0)
    filename = url.rsplit("/", 1)[-1]
    return url, filename


def version_from_filename(filename: str) -> str:
    """从 .xpi 文件名中提取版本号。"""
    match = _VERSION_RE.search(filename)
    return match.group(1) if match else "latest"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()

    downloads: List[Dict[str, str]] = []
    max_version = "0"
    failed_extensions: List[str] = []

    for slug, display_name in EXTENSIONS:
        page_url = ADDON_HOST + slug + "/"
        try:
            html = fetch_text(page_url)
            xpi_url, xpi_filename = extract_xpi_url(html, slug)
            ext_version = version_from_filename(xpi_filename)
            if ext_version != "latest" and ext_version > max_version:
                max_version = ext_version
        except (urllib.error.URLError, OSError, ValueError) as exc:
            failed_extensions.append(f"{display_name}（{slug}）：{exc}")
            continue

        downloads.append(
            {
                "url": xpi_url,
                "filename": xpi_filename,
                "name": display_name,
            }
        )

    if not downloads:
        fail("所有扩展页面均解析失败。" + "；".join(failed_extensions))

    notes_parts: List[str] = []
    if failed_extensions:
        notes_parts.append("以下扩展获取失败（已跳过）：" + "；".join(failed_extensions))
    notes_parts.append(f"成功获取 {len(downloads)}/{len(EXTENSIONS)} 个扩展的下载链接。")

    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": max_version if max_version != "0" else "latest",
            "downloads": downloads,
            "architecture": "all",
            "source": ADDON_HOST,
            "notes": " ".join(notes_parts),
        }
    )


if __name__ == "__main__":
    main()
