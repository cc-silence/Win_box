"""获取 VMware Workstation 五个版本的下载信息。

输出一个多文件结果：最新版本、25H2、17、16 和 15。用户在下载页勾选其中一个版本后，
统一更新脚本会根据安装包文件名决定是否需要写入旧版本注册码。中文语言包仍由独立软件项
提供，更新脚本会在更新 VMware 后强制使用该下载项提供的语言包。
"""

from __future__ import annotations

import argparse
import html
import http.client
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


SOFTWARE_NAME = "VMware Workstation"
MAIN_OWNER = "201853910"
MAIN_REPO = "VMwareWorkstation"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True

# 固定版本使用已确认的最后 Windows 安装包，避免用户选择固定版本后实际下载内容随仓库
# latest 变化。25H2 仍从 Release 页面提取 25H2u1，17/16/15 使用固定安装包直链。
FIXED_DOWNLOADS = (
    {
        "name": "VMware 25H2（固定 25H2u1）",
        "tag": "25H2",
        "preferred_version": "25H2u1",
    },
    {
        "name": "VMware 17（固定版）",
        "url": "https://github.com/201853910/VMwareWorkstation/releases/download/17.0/VMware-workstation-full-17.6.4-24832109.exe",
        "filename": "VMware-workstation-full-17.6.4-24832109.exe",
        "version": "17.6.4",
    },
    {
        "name": "VMware 16（固定 16.2.5）",
        "url": "https://github.com/201853910/VMwareWorkstation/releases/download/16.0/VMware-workstation-full-16.2.5-20904516.exe",
        "filename": "VMware-workstation-full-16.2.5-20904516.exe",
        "version": "16.2.5",
    },
    {
        "name": "VMware 15（固定 15.5.7）",
        "url": "https://github.com/201853910/VMwareWorkstation/releases/download/15.0/VMware-workstation-full-15.5.7-17171714.exe",
        "filename": "VMware-workstation-full-15.5.7-17171714.exe",
        "version": "15.5.7",
    },
)

# 25H2 不再自带中文资源。该 ZIP 仍由第三方仓库维护，但作为 25H2 的下载依赖交给
# WinBox/aria2 获取，避免更新脚本绕过用户选择的网络通道自行联网。

def output_json(payload: dict[str, Any], exit_code: int = 0) -> None:
    """输出 WinBox 解析用 JSON 并以指定退出码结束。

    参数 payload 是检测结果；exit_code 为脚本退出码。返回值：无。
    副作用：向标准输出写 JSON 后立即结束进程，输出中不能混入调试文字。
    """

    # Windows 控制台的默认代码页可能是 GBK。脚本宿主固定按 UTF-8 读取 JSON，
    # 因此不能依赖 print() 自动选择的 stdout 编码。
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()
    os._exit(exit_code)


def fail(message: str, **extra: Any) -> None:
    """输出失败结果。

    参数 message 是普通用户可读的失败原因；extra 为定位来源的补充字段。
    返回值：无。副作用：结束脚本并让 WinBox 将本次检测标为失败。
    """

    payload: dict[str, Any] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def _is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断网络错误是否是本机证书链不完整导致的验证失败。"""

    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def request_url(url: str, method: str | None = None) -> tuple[http.client.HTTPResponse, bool]:
    """请求 GitHub 地址，必要时仅对证书链错误使用不校验证书的重试。

    参数 url 是完整 HTTPS 地址；method 可传 GET 或 HEAD。返回值为 (响应, 是否降级)。
    副作用：发起网络请求；网络失败会输出失败 JSON 并结束脚本。
    """

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method=method)
    try:
        return urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT), False
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace") if error.fp else ""
        fail(f"HTTP 请求失败 ({error.code})：{url} | {body[:200]}", source=url)
    except urllib.error.URLError as error:
        if not (ALLOW_INSECURE_SSL_FALLBACK and _is_certificate_error(error)):
            fail(f"HTTP 请求失败：{error}", source=url)
        try:
            return urllib.request.urlopen(
                request,
                timeout=REQUEST_TIMEOUT,
                context=ssl._create_unverified_context(),
            ), True
        except urllib.error.HTTPError as fallback_error:
            body = fallback_error.read().decode("utf-8", errors="replace") if fallback_error.fp else ""
            fail(f"HTTP 请求失败(证书降级后) ({fallback_error.code})：{url} | {body[:200]}", source=url)
        except urllib.error.URLError as fallback_error:
            fail(f"HTTP 请求失败(证书降级后)：{fallback_error}", source=url)
    raise RuntimeError("网络请求未返回响应")


def latest_tag(owner: str, repo: str) -> tuple[str, bool]:
    """通过 releases/latest 的 HEAD 跳转获取仓库最新 Release 标签。

    参数 owner、repo 是 GitHub 仓库坐标。返回值是 (标签, 是否使用证书降级)。
    副作用：发送一个 HEAD 请求；不调用 api.github.com。
    """

    latest_url = f"https://github.com/{owner}/{repo}/releases/latest"
    response, insecure_ssl = request_url(latest_url, method="HEAD")
    match = re.search(r"/releases/tag/([^/]+?)/?$", response.geturl())
    if not match or not match.group(1).strip():
        fail("releases/latest 跳转地址不包含版本号信息。", source=latest_url)
    return urllib.parse.unquote(match.group(1).strip()), insecure_ssl


def release_page_url(owner: str, repo: str, tag: str) -> str:
    """构造指定 Release 的页面地址，正确转义标签中的 URL 特殊字符。"""

    return f"https://github.com/{owner}/{repo}/releases/tag/{urllib.parse.quote(tag, safe='')}"


def installer_version_key(value: str) -> tuple:
    """比较同一 Release 页内多个 Windows EXE 安装包的新旧。

    参数 value 是 Release 页里的相对路径。返回值是可直接比较的元组，越大越新。
    副作用：无。支持 Broadcom 年半命名（如 26H1u1-25688693）和传统点分命名
    （如 17.6.4-24832109）；都匹配不到时排最后，避免取页面第一个旧包。
    """

    filename = value.rsplit("/", 1)[-1]
    half_match = re.search(r"full[-_](\d+)[hH](\d+)(?:[uU](\d+))?(?:[-_](\d+))?", filename, re.IGNORECASE)
    if half_match:
        return (
            1,
            int(half_match.group(1)),
            int(half_match.group(2)),
            int(half_match.group(3) or 0),
            int(half_match.group(4) or 0),
        )
    version_match = re.search(r"(?:full[-_])([0-9]+(?:\.[0-9]+)+)(?:[-_]([0-9]+))?", filename, re.IGNORECASE)
    if not version_match:
        return (0,)
    semantic = tuple(int(part) for part in version_match.group(1).split("."))
    build = int(version_match.group(2) or 0)
    return (0,) + semantic + (build,)


def display_version_for_filename(filename: str, fallback: str) -> str:
    """从已选安装包文件名提取展示版本号。

    参数 filename 是已选安装包文件名；fallback 是提不到时的回退文本（如 tag）。
    返回值如 26H1u1、17.6.4。副作用：无。顶层 version 字段用它，下载页“最新版本”
    列显示的就是实际选中的文件版本，而不是 Release tag。
    """

    stem = str(filename or "")
    half_match = re.search(r"full[-_](\d+)[hH](\d+)(?:[uU](\d+))?", stem, re.IGNORECASE)
    if half_match:
        update = f"u{half_match.group(3)}" if half_match.group(3) else ""
        return f"{half_match.group(1)}H{half_match.group(2)}{update}"
    dotted_match = re.search(r"full[-_]([0-9]+(?:\.[0-9]+)+)", stem, re.IGNORECASE)
    if dotted_match:
        return dotted_match.group(1)
    return fallback


def find_windows_installer(tag: str, preferred_version: str | None = None) -> tuple[str, str]:
    """从主程序 Release 页面提取 Windows EXE 安装包。

    参数 tag 是主程序 Release 标签；preferred_version 不为空时只选择文件名包含该版本的
    安装包。返回值为 (URL, 文件名)。副作用：读取 Release HTML；找不到资源时结束脚本。
    """

    page_url = release_page_url(MAIN_OWNER, MAIN_REPO, tag)
    response, _ = request_url(page_url)
    page_text = response.read().decode("utf-8", errors="replace")
    pattern = (
        rf'/{re.escape(MAIN_OWNER)}/{re.escape(MAIN_REPO)}/releases/download/'
        rf'{re.escape(tag)}/[^"\']+\.exe'
    )
    matches = [html.unescape(value) for value in re.findall(pattern, page_text, flags=re.IGNORECASE)]
    if preferred_version:
        expected = preferred_version.lower()
        matches = [value for value in matches if expected in value.rsplit("/", 1)[-1].lower()]
    if not matches:
        suffix = f"（要求版本：{preferred_version}）" if preferred_version else ""
        fail(f"未在 VMware Release 页面找到 Windows EXE 安装包{suffix}。", source=page_url)
    # Release 页面通常按旧版本到新版本排列，不能直接取第一个，否则“VMware 17”
    # 可能下载成 17.0.0。按文件名里的语义版本和构建号取最高值。
    relative_path = max(matches, key=installer_version_key)
    return f"https://github.com{relative_path}", relative_path.rsplit("/", 1)[-1]


def normalized_version(tag: str) -> str:
    """去掉 GitHub 标签的 v 前缀，返回 WinBox 用于比较的版本文本。"""

    return tag[1:] if tag.lower().startswith("v") else tag


def build_download_result(main_tag: str, preferred_version: str | None = None) -> dict[str, Any]:
    """构建 VMware 主安装包的 WinBox 检测结果。

    参数 main_tag 指定 VMware Release；preferred_version 可限定 Release 中的具体更新包。
    返回值为可直接输出的 JSON dict。副作用：访问主程序 Release 页面。
    """

    installer_url, installer_filename = find_windows_installer(main_tag, preferred_version)
    version = preferred_version or normalized_version(main_tag)
    return {
        "success": True,
        "name": SOFTWARE_NAME,
        "version": version,
        "url": installer_url,
        "filename": installer_filename,
        "architecture": "x64",
        "source": f"https://github.com/{MAIN_OWNER}/{MAIN_REPO}/releases",
        "notes": f"VMware 主安装包：{installer_filename}。第三方中文语言包请通过独立下载项获取。",
    }


def build_multi_download_result() -> dict[str, Any]:
    """构建最新、25H2、17、16、15 五个安装包的多文件结果。

    返回值：WinBox 下载页使用的多文件 JSON。副作用：访问最新 Release 和 25H2
    固定 Release 页面；17/16/15 使用固定直链，不下载文件本身。
    """

    latest_tag_value, latest_insecure = latest_tag(MAIN_OWNER, MAIN_REPO)
    downloads: list[dict[str, str]] = []
    latest = build_download_result(latest_tag_value)
    latest_display = display_version_for_filename(
        str(latest["filename"]), normalized_version(latest_tag_value)
    )
    downloads.append({
        "url": str(latest["url"]),
        "filename": str(latest["filename"]),
        "name": f"VMware 最新版（{latest_display}）",
    })

    for fixed in FIXED_DOWNLOADS:
        if "url" in fixed:
            downloads.append({
                "url": str(fixed["url"]),
                "filename": str(fixed["filename"]),
                "name": str(fixed["name"]),
            })
            continue
        installer_url, installer_filename = find_windows_installer(
            str(fixed["tag"]),
            str(fixed["preferred_version"]) if fixed.get("preferred_version") else None,
        )
        downloads.append({
            "url": installer_url,
            "filename": installer_filename,
            "name": str(fixed["name"]),
        })

    notes = "包含 VMware 最新版、25H2、17、16、15 五个安装包选项。"
    if latest_insecure:
        notes += " 最新版本查询因本机证书链问题使用了证书降级重试。"
    latest_version = display_version_for_filename(
        str(latest["filename"]), normalized_version(latest_tag_value)
    )
    return {
        "success": True,
        "name": SOFTWARE_NAME,
        "version": latest_version,
        "downloads": downloads,
        "architecture": "x64",
        "source": f"https://github.com/{MAIN_OWNER}/{MAIN_REPO}/releases",
        "notes": notes,
    }


def main() -> None:
    """处理架构参数并输出五个 VMware 版本的多文件下载结果。"""

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    if (args.arch or "x64") not in ("x64", "x86"):
        fail(f"不支持的架构参数：{args.arch}")
    if args.arch == "x86":
        fail("VMware Workstation 仅提供 64 位版本。")
    output_json(build_multi_download_result())


if __name__ == "__main__":
    main()
