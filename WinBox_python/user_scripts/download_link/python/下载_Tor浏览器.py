"""获取 Tor 浏览器 (Tor Browser) 最新版本和 Windows 便携版下载链接。

脚本直接读取 Tor 官方按 Windows 架构维护的发布 JSON，
使用 version、binary 字段返回当前官方版本及完整下载地址。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict


SOFTWARE_NAME = "Tor 浏览器"
RELEASE_METADATA_URLS = {
    "x64": "https://aus1.torproject.org/torbrowser/update_3/release/download-windows-x86_64.json",
    "x86": "https://aus1.torproject.org/torbrowser/update_3/release/download-windows-i686.json",
}
TRUSTED_DOWNLOAD_HOST = "dist.torproject.org"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 30


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 可解析的 JSON 并以指定状态码结束。"""

    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出解析失败信息。"""

    payload: Dict[str, object] = {
        "success": False,
        "name": SOFTWARE_NAME,
        "error": message,
    }
    payload.update(extra)
    output_json(payload, 1)


def fetch_release_metadata(source_url: str) -> Dict[str, Any]:
    """从 Tor 官方元数据接口读取当前发布对象。"""

    request = urllib.request.Request(
        source_url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        fail(
            f"Tor 官方版本接口返回 HTTP {error.code}。",
            source=source_url,
        )
    except urllib.error.URLError as error:
        fail(
            f"无法连接 Tor 官方版本接口：{error}",
            source=source_url,
        )

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        fail(
            f"Tor 官方版本接口返回的内容不是合法 JSON：{error}",
            source=source_url,
        )

    if not isinstance(data, dict):
        fail("Tor 官方版本接口返回的数据不是对象。", source=source_url)
    return data


def parse_release_metadata(
    data: Dict[str, Any],
    architecture: str,
    source_url: str,
) -> Dict[str, str]:
    """校验官方 JSON，并取出版本、完整链接和文件名。"""

    version = data.get("version")
    version = version.strip() if isinstance(version, str) else version
    binary_url = data.get("binary")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", version):
        fail("Tor 官方版本接口中的 version 字段无效。", source=source_url)
    if not isinstance(binary_url, str):
        fail("Tor 官方版本接口中缺少 binary 下载地址。", source=source_url)

    try:
        parsed_url = urllib.parse.urlsplit(binary_url)
    except ValueError:
        fail("Tor 官方版本接口返回了无效的 Windows 下载地址。", source=source_url)
    platform = {"x64": "x86_64", "x86": "i686"}.get(architecture)
    expected_filename = f"tor-browser-windows-{platform}-portable-{version}.exe"
    filename = urllib.parse.unquote(parsed_url.path.rsplit("/", 1)[-1])
    if (
        parsed_url.scheme.lower() != "https"
        or parsed_url.hostname != TRUSTED_DOWNLOAD_HOST
        or parsed_url.netloc.lower() != TRUSTED_DOWNLOAD_HOST
        or parsed_url.query or parsed_url.fragment
        or re.search(r"[\x00-\x20\x7f]", binary_url)
        or platform is None
        or filename != expected_filename
        or urllib.parse.unquote(parsed_url.path) != f"/torbrowser/{version}/{expected_filename}"
    ):
        fail(
            "Tor 官方版本接口返回了无效的 Windows 下载地址。",
            source=source_url,
            download_url=binary_url,
        )

    return {
        "version": version,
        "url": binary_url,
        "filename": filename,
        "architecture": architecture,
    }


def main() -> None:
    """按 --arch 选择 x64/x86 官方元数据，然后输出下载信息。"""

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    architecture = str(args.arch or "x64").strip().lower()
    source_url = RELEASE_METADATA_URLS.get(architecture)
    if source_url is None:
        fail(f"不支持的架构参数：{architecture}，仅支持 x64 和 x86。")

    metadata = fetch_release_metadata(source_url)
    info = parse_release_metadata(metadata, architecture, source_url)
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": info["version"],
            "url": info["url"],
            "filename": info["filename"],
            "architecture": info["architecture"],
            "source": source_url,
            "notes": (
                f"Tor 浏览器官方直链；版本 {info['version']}，"
                f"架构 {info['architecture']}。"
            ),
        }
    )


if __name__ == "__main__":
    main()
