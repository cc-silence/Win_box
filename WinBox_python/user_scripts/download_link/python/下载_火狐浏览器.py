"""获取 Firefox ESR 最新版本和 Windows 安装包下载链接。

使用 Mozilla 产品 API 获取最新 ESR 版本号，然后构造下载链接。
默认下载 64 位、繁体中文版（zh-TW）；可在配置区修改语言和架构。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Any, Dict


# ==================== 用户常改配置区 ====================
SOFTWARE_NAME = "火狐浏览器"
# Mozilla 产品版本 API
VERSION_API = "https://product-details.mozilla.org/1.0/firefox_versions.json"
# 下载参数
ARCH = "win64"         # win64 或 win32
LANG = "zh-TW"         # 语言代码，如 zh-CN、zh-TW、en-US
INSTALLER_LANG = "zh-TW"  # 安装包语言（与 LANG 通常一致）
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def fetch_json(url: str) -> tuple[Dict[str, Any], bool]:
    """请求 Mozilla 版本 API，返回 JSON 字典。"""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    insecure_ssl = False
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            text = response.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as response:
                    text = response.read().decode("utf-8", errors="replace")
                    insecure_ssl = True
            except urllib.error.URLError as fallback_error:
                fail(f"请求 Mozilla 版本信息失败（证书降级后）：{fallback_error}")
        else:
            fail(f"请求 Mozilla 版本信息失败：{error}")

    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        fail(f"Mozilla 版本 API 返回内容不是合法 JSON：{error}", source=url)

    if not isinstance(data, dict):
        fail("Mozilla 版本 API 返回的数据结构不是对象。", source=url)

    return data, insecure_ssl


def esr_version_from_api(data: Dict[str, Any]) -> str:
    """从版本 API 响应中提取 FIREFOX_ESR 版本号。"""
    version = data.get("FIREFOX_ESR")
    if not version or not isinstance(version, str):
        # 备选字段（API 版本不同时）
        version = data.get("FIREFOX_ESR_NEXT") or data.get("LATEST_FIREFOX_RELEASED_ESR")
    if not version or not isinstance(version, str):
        fail("Mozilla 版本 API 中没有找到 FIREFOX_ESR 字段。", source=VERSION_API)
    return version.strip()


def comparable_esr_version(version: str) -> str:
    """把 Mozilla ESR 发布号转成可和本地 EXE 对比的版本号。

    主要作用：Mozilla API 可能返回 `140.12.0esr`，但 Windows EXE
    文件版本通常是 `140.12.0`。如果直接把 `esr` 后缀交给界面，
    会让用户误以为本地版本落后。
    输入参数：version 是 Mozilla API 返回的原始发布版本。
    返回值：去掉 ESR 后缀后的数字版本；无法识别时返回原值。
    副作用：无；下载链接和文件名仍继续使用原始发布版本。
    """
    text = str(version or "").strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)*)esr", text, flags=re.IGNORECASE)
    if match:
        return match.group(1)
    return text


def build_download_url(version: str) -> str:
    """根据 ESR 版本号和用户配置的架构/语言，构造下载链接。"""
    return (
        f"https://download-installer.cdn.mozilla.net/pub/firefox/releases/"
        f"{version}/{ARCH}/{INSTALLER_LANG}/"
        f"Firefox%20Setup%20{version}.exe"
    )


def architecture_label() -> str:
    return "x64" if ARCH == "win64" else "x86"


def download_filename(version: str) -> str:
    """生成包含架构标识的文件名，避免 x64/x86 文件名冲突。"""
    label = architecture_label()
    return f"Firefox Setup {version} {label}.exe"


def main() -> None:
    """脚本入口：获取 ESR 版本号、构造下载链接、输出 JSON。

    支持 --arch 参数指定架构（x64/x86），不传则默认 x64（win64）。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    if args.arch:
        global ARCH
        ARCH = "win64" if args.arch == "x64" else "win32"

    data, insecure_ssl = fetch_json(VERSION_API)
    release_version = esr_version_from_api(data)
    version = comparable_esr_version(release_version)
    url = build_download_url(release_version)
    filename = download_filename(release_version)
    notes = (
        f"Firefox ESR {release_version}（{ARCH} / {LANG}）；"
        "本脚本使用 Mozilla 产品 API 获取版本号并构造 CDN 下载链接。"
    )
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "release_version": release_version,
            "url": url,
            "filename": filename,
            "architecture": architecture_label(),
            "source": f"https://www.mozilla.org/firefox/all/#product-desktop-esr",
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
