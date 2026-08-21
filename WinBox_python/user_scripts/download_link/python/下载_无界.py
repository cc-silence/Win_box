"""获取无界浏览 (UltraSurf) 最新版本和 Windows 下载链接。

无界浏览的发布方式比较特殊：版本号写在 wujieliulan/forum 的 README 页面上，
下载文件则放在 wujieliulan/download 仓库的 raw/master/ 目录下，文件名固定为 u.exe。
本脚本通过抓取 forum README 页面获取最新版本号。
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
SOFTWARE_NAME = "无界"
FORUM_URL = "https://raw.githubusercontent.com/wujieliulan/forum/master/README.md"
DOWNLOAD_URL_TEMPLATE = "https://github.com/wujieliulan/download/raw/master/{filename}"
DOWNLOAD_FILENAME = "u.exe"
HOME_PAGE = "https://github.com/wujieliulan/forum"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
REQUEST_TIMEOUT = 30


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def _urlopen_with_fallback(url: str) -> tuple[str, bool]:
    """下载 URL 内容，SSL 失败时降级为不验证证书重试一次。返回 (text, insecure_ssl)。"""
    headers = {"User-Agent": USER_AGENT}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.read().decode("utf-8", errors="replace"), False
    except urllib.error.URLError as err:
        if "CERTIFICATE_VERIFY_FAILED" in str(err):
            context = ssl._create_unverified_context()
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as response:
                return response.read().decode("utf-8", errors="replace"), True
        fail(f"无法连接到 {url}：{err}", source=url)


def fetch_version() -> str:
    """从 forum README 页面提取无界浏览最新版本号。

    页面内容格式：
        ## Windows版： 无界浏览 21.32

    返回版本字符串如 "21.32"；提取失败时返回 "latest"。
    """
    text, _insecure_ssl = _urlopen_with_fallback(FORUM_URL)
    match = re.search(
        r"Windows版[：:]\s*无界浏览\s*([\d.]+)",
        text,
    )
    if match:
        return match.group(1)
    # 尝试宽松匹配
    match = re.search(r"无界浏览\s*([\d.]+)", text)
    if match:
        return match.group(1)
    return "latest"


def main() -> None:
    """脚本入口：抓取 forum 版本号、输出下载信息。

    支持 --arch 参数指定架构（x64/x86），不传则默认 x86（无界只有 32 位）。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x86"

    try:
        version = fetch_version()
    except Exception as err:
        fail(f"获取版本信息失败：{err}", source=FORUM_URL)

    download_url = DOWNLOAD_URL_TEMPLATE.format(filename=DOWNLOAD_FILENAME)
    notes = (
        "无界浏览通过 wujieliulan/forum 发布版本信息；"
        f"当前最新版本为 {version}。"
    )
    if req_arch != "x86":
        notes += f" 注意：你选择了 {req_arch}，但无界官方只有 32 位版本，已下载 32 位版本。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": download_url,
            "filename": DOWNLOAD_FILENAME,
            "architecture": "x86",
            "source": HOME_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
