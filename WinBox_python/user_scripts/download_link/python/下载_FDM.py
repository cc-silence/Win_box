"""获取 Free Download Manager 最新版本和 Windows 安装包下载链接。

这个脚本只负责查询下载信息，并把结果以 JSON 输出给 WinBox。
真正的下载、安装和更新后处理由 WinBox 的下载队列和更新方案执行。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import urllib.request
from html.parser import HTMLParser
from typing import Dict, List


# ==================== 用户常改配置区 ====================
SOFTWARE_NAME = "Free Download Manager"
HOME_PAGE_URL = "https://www.freedownloadmanager.org/download.htm"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25


class LinkParser(HTMLParser):
    """提取页面里的 a 标签链接，避免依赖 BeautifulSoup。"""

    def __init__(self) -> None:
        super().__init__()
        self.links: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple]) -> None:
        if tag.lower() != "a":
            return
        for name, value in attrs:
            if name.lower() == "href" and value:
                self.links.append(value.strip())


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """向 WinBox 输出标准 JSON，避免混入调试文字导致解析失败。"""

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败结果，并使用非 0 退出码告诉 WinBox 查询失败。"""

    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def fetch_html(url: str) -> str:
    """通过 WINBOX_CURL 获取页面内容。

    代理（如 VPN/抓包工具）可能对 urllib 的 SSL 握手返回 HTTP 500 或
    拦截连接，但对 curl 的行为不同。统一使用 WINBOX_CURL 子进程获取页面，
    与 IDM 下载脚本（get_idm_url.py）相同的策略。
    """
    curl = os.environ.get("WINBOX_CURL")
    if not curl:
        fail("未找到 curl 可执行文件（WINBOX_CURL 环境变量未设置）")

    status_marker = "\n__WINBOX_HTTP_STATUS__="
    result = subprocess.run(
        [
            curl,
            "-k",
            "-sS",
            "-L",
            "--max-time",
            str(REQUEST_TIMEOUT),
            "-w",
            status_marker + "%{http_code}",
            url,
        ],
        capture_output=True, timeout=REQUEST_TIMEOUT + 5,
    )
    output = result.stdout.decode("utf-8", errors="replace")
    html, marker, status = output.rpartition(status_marker)
    if result.returncode != 0 or not marker or not html.strip():
        fail(f"curl 请求 FDM 下载页面失败 (rc={result.returncode})")
    if not status.startswith("2"):
        fail(
            f"FDM 官网下载页返回 HTTP {status or '未知状态'}。"
            "当前直连出口无法取得版本信息，请切换代理后重试。"
        )
    return html


def current_architecture() -> str:
    """按当前系统架构选择默认安装包。"""

    machine = platform.machine().lower()
    return "x64" if machine in {"amd64", "x86_64"} else "x86"


def normalize_url(href: str) -> str:
    """把相对地址转换成绝对下载地址。"""

    return urllib.request.urljoin(HOME_PAGE_URL, href)


def version_from_filename(filename: str) -> str:
    """从安装包文件名里尽量提取版本号，提取不到时返回 unknown。"""

    match = re.search(r"(\d+(?:\.\d+){1,3})", filename)
    return match.group(1) if match else "unknown"


def version_from_page(html: str) -> str:
    """从页面 HTML 文本中提取 FDM 版本号（例如 'FDM 6.34.3 for Windows'）。"""

    match = re.search(r"FDM\s+([\d]+\.[\d]+(?:\.[\d]+)?)", html)
    return match.group(1) if match else ""


def find_download(html: str, arch: str) -> Dict[str, str]:
    """从 FDM 下载页里查找当前架构对应的安装包链接。"""

    parser = LinkParser()
    parser.feed(html)
    candidates: List[Dict[str, str]] = []

    for href in parser.links:
        url = normalize_url(href)
        filename = url.rsplit("/", 1)[-1].split("?", 1)[0]
        lower_name = filename.lower()
        if not re.search(r"fdm.*setup.*\.exe$", lower_name):
            continue
        if arch == "x64" and "x86" in lower_name and "x64" not in lower_name:
            continue
        if arch == "x86" and "x64" in lower_name:
            continue
        candidates.append(
            {
                "url": url,
                "filename": filename,
                "version": version_from_filename(filename),
            }
        )

    if not candidates:
        fail("没有在 FDM 下载页面找到匹配的 Windows 安装包链接。", architecture=arch)

    # 官网通常只给最新版本；如果有多个链接，优先选择文件名里含当前架构标识的。
    def score(item: Dict[str, str]) -> int:
        name = item["filename"].lower()
        if arch == "x64" and "x64" in name:
            return 2
        if arch == "x86" and "x86" in name:
            return 2
        return 1

    best = max(candidates, key=score)

    # 最新版本的文件名（fdm_x64_setup.exe）不含版本号，从页面 HTML 补充提取
    if best["version"] == "unknown":
        page_ver = version_from_page(html)
        if page_ver:
            best["version"] = page_ver

    return best


def main() -> None:
    """脚本入口：读取架构参数、解析页面、输出下载信息。"""

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    arch = args.arch or current_architecture()
    if arch not in {"x64", "x86"}:
        fail("架构参数只支持 x64 或 x86。", architecture=arch)

    html = fetch_html(HOME_PAGE_URL)
    download = find_download(html, arch)
    notes = "FDM 官网下载页解析（curl 获取）；脚本会按下载项选择的架构返回安装包。"

    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": download["version"],
            "url": download["url"],
            "filename": download["filename"],
            "architecture": arch,
            "source": HOME_PAGE_URL,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
