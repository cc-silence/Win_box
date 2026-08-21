"""获取 VPN Gate 客户端最新版本和下载链接。"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any


SOFTWARE_NAME = "VPN Gate"
DOWNLOAD_PAGE = "https://www.vpngate.net/cn/download.aspx"
REQUEST_TIMEOUT = 30
DOWNLOAD_HEADERS = [
    "Referer: https://www.vpngate.net/cn/download.aspx",
    "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
]


def output_json(payload: dict[str, Any], exit_code: int = 0) -> None:
    """输出 WinBox 标准 JSON 并结束当前脚本进程。

    参数 payload 是脚本结果，exit_code 为进程退出码。返回值无。
    副作用：向 stdout 输出 JSON 后立即结束进程；使用 os._exit 避免宿主把
    SystemExit 当作脚本异常显示堆栈。
    """

    print(json.dumps(payload, ensure_ascii=False), flush=True)
    os._exit(exit_code)


def fail(message: str) -> None:
    """输出用户可读失败 JSON，并以非零退出码结束。"""

    output_json({"success": False, "name": SOFTWARE_NAME, "error": message}, 1)


def fetch_download_page() -> str:
    """通过 ScriptRunner 注入的 WinBox 内置 curl 获取官网页面。

    返回值是 UTF-8 解码后的页面文本。副作用：使用当前 WinBox 直连或代理通道
    发起网络请求；不回退系统 curl，保证打包后不依赖用户机器环境。
    """

    curl = os.environ.get("WINBOX_CURL", "")
    if not curl or not os.path.isfile(curl):
        fail("未检测到 WinBox 内置 curl 环境（WINBOX_CURL 缺失或文件不存在）")
    try:
        result = subprocess.run(
            [curl, "-k", "-sS", "-L", "--max-time", str(REQUEST_TIMEOUT), DOWNLOAD_PAGE],
            capture_output=True,
            timeout=REQUEST_TIMEOUT + 5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        fail(f"WinBox 内置 curl 请求 VPN Gate 下载页面失败：{exc}")
    if result.returncode != 0 or not result.stdout.strip():
        fail(f"WinBox 内置 curl 请求 VPN Gate 下载页面失败（退出码：{result.returncode}）")
    return result.stdout.decode("utf-8", errors="replace")


def main() -> None:
    """解析 VPN Gate 下载页并输出最新 ZIP 下载链接。"""

    html = fetch_download_page()
    match = re.search(r'href="(https://[^"]+vpngate-client[^"]+\.zip)"', html)
    if not match:
        fail("未在 VPN Gate 下载页面中找到客户端 ZIP 下载链接")

    download_url = match.group(1)
    filename = os.path.basename(download_url)
    build_match = re.search(r"build[.-]?(\d+)", filename, re.IGNORECASE)
    version = build_match.group(1) if build_match else "unknown"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": download_url,
            "filename": filename,
            "architecture": "x86",
            "source": DOWNLOAD_PAGE,
            "notes": "VPN Gate 官网直链（WinBox 内置 curl 获取）",
            # 下载镜像会检查来源页面和浏览器标识。只把请求头交给 VPN Gate 这个任务，
            # 不修改 aria2 全局配置，也不会影响其他软件下载。
            "download_headers": DOWNLOAD_HEADERS,
        }
    )


if __name__ == "__main__":
    main()
