"""获取微软 Windows Defender 离线病毒库最新安装包下载链接。

这个脚本通过微软 fwlink 重定向获取当前架构对应的 mpam-fe 安装包。
mpam-fe 是微软官方提供的 Windows Defender 离线病毒定义更新包，
适用于无法联网更新或需要批量更新的场景。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import ssl
import urllib.error
import urllib.request
from datetime import datetime
from typing import Dict


# ==================== 配置区 ====================
SOFTWARE_NAME = "微软病毒库"
# 微软 fwlink 重定向链接，arch 参数决定架构
DOWNLOAD_URL_X64 = "https://go.microsoft.com/fwlink/?LinkID=121721&arch=x64"
DOWNLOAD_URL_X86 = "https://go.microsoft.com/fwlink/?LinkID=121721&arch=x86"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
REQUEST_TIMEOUT = 30
# Windows Python 证书链可能不完整，需要降级重试
ALLOW_INSECURE_SSL_FALLBACK = True


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 后续执行器可以直接解析的 JSON。"""

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON。"""

    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断是否为证书校验失败。"""

    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def follow_redirect(url: str) -> tuple[str, bool]:
    """跟踪 fwlink 重定向，获取最终下载地址。

    返回值：(最终URL, 是否使用了证书降级)
    """

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.geturl(), False
    except urllib.error.URLError as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as response:
                    return response.geturl(), True
            except urllib.error.URLError as fallback_error:
                fail(f"跟踪微软下载链接失败：{fallback_error}")
        fail(f"跟踪微软下载链接失败：{error}")
        return "", False  # 不会执行到这里，但满足类型检查


def current_architecture() -> str:
    """检测当前系统架构。"""

    machine = platform.machine().lower()
    return "x64" if machine in {"amd64", "x86_64"} else "x86"


def main() -> None:
    """脚本入口：跟踪重定向获取下载链接，输出 JSON。"""

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None, help="指定架构：x64 或 x86")
    args = parser.parse_args()
    arch = args.arch or current_architecture()

    # 根据架构选择对应的 fwlink URL
    fwlink_url = DOWNLOAD_URL_X64 if arch == "x64" else DOWNLOAD_URL_X86
    filename = f"mpam-fe{'64' if arch == 'x64' else '32'}.exe"

    # 跟踪重定向获取真实下载地址
    final_url, insecure_ssl = follow_redirect(fwlink_url)

    # 使用当前日期作为版本号，因为病毒库每日更新
    version = datetime.now().strftime("%Y.%m.%d")

    notes = f"微软官方 Windows Defender 离线病毒定义更新包（{arch}），通过 fwlink 重定向获取最新版本。"
    if insecure_ssl:
        notes += " 本机 Python 证书链校验失败，本次已按脚本配置降级重试。"

    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": version,
            "url": final_url,
            "filename": filename,
            "architecture": arch,
            "source": "https://www.microsoft.com/en-us/wds/definitions",
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
