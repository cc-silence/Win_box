"""从 VeraCrypt 官网当前列出的 Windows EXE 安装链接获取版本和下载信息。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
import re
from typing import Dict
from html.parser import HTMLParser
import urllib.parse


# ==================== 用户常改配置区 ====================
SOFTWARE_NAME = "VeraCrypt"
DOWNLOAD_PAGE = "https://veracrypt.io/en/Downloads.html"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
MAX_PAGE_BYTES = 1024 * 1024


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 可解析的 JSON。

    参数：
        payload: 要输出的 JSON 对象。
        exit_code: 进程退出码，0 表示成功，非 0 表示脚本失败。
    返回值：
        无。函数会直接结束当前进程。
    副作用：
        向标准输出打印 JSON，并结束脚本进程。
    """
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON。

    参数：
        message: 给 WinBox 和用户看的错误原因。
        extra: 附加排查字段，例如 source、pattern。
    返回值：
        无。函数会用非 0 退出码结束脚本。
    副作用：
        向标准输出打印失败 JSON。
    """
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


class _InstallerLinks(HTMLParser):
    """收集官网链接，不依赖页面标题或最大版本号。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def parse_windows_installer(page: str) -> Dict[str, str]:
    """只接受官网列出的安装版 EXE；版本不唯一时拒绝猜测。"""
    parser = _InstallerLinks()
    parser.feed(page)
    parser.close()
    candidates = set()
    for href in parser.links:
        try:
            parsed = urllib.parse.urlsplit(urllib.parse.urljoin(DOWNLOAD_PAGE, href))
        except ValueError:
            continue
        if (parsed.scheme.lower() != "https" or parsed.netloc.lower() not in {"github.com", "launchpad.net"}
                or parsed.query or parsed.fragment):
            continue
        filename = urllib.parse.unquote(parsed.path.rsplit("/", 1)[-1])
        match = re.fullmatch(r"VeraCrypt[ .]Setup[ .]([0-9]+(?:\.[0-9]+){1,3})\.exe", filename, re.IGNORECASE)
        if not match:
            continue
        version = match.group(1)
        path = urllib.parse.unquote(parsed.path)
        if parsed.netloc.lower() == "github.com":
            expected = f"/veracrypt/VeraCrypt/releases/download/VeraCrypt_{version}/{filename}"
        else:
            expected = f"/veracrypt/trunk/{version}/+download/{filename}"
        if path.casefold() != expected.casefold():
            continue
        canonical = urllib.parse.urlunsplit(("https", parsed.netloc.lower(),
            urllib.parse.quote(path, safe="/+"), "", ""))
        candidates.add((version, canonical))
    if not candidates:
        raise ValueError("官网未找到可验证的 Windows EXE 安装链接，请检查官网下载页。")
    if len({version for version, _url in candidates}) != 1:
        raise ValueError("官网列出了多个 Windows EXE 安装版本，无法唯一确定，请核对官网下载页。")
    version, url = min(candidates, key=lambda item: (urllib.parse.urlsplit(item[1]).netloc != "github.com", item[1]))
    return {"version": version, "url": url, "filename": f"VeraCrypt_Setup_{version}.exe"}


def fetch_windows_release() -> Dict[str, str]:
    """通过 WinBox 自带 curl 读官网，继承代理并保持证书校验。"""
    curl = os.environ.get("WINBOX_CURL", "")
    if not curl or not Path(curl).is_file():
        fail("未找到 WinBox 自带 curl，请通过 WinBox 运行检测并检查 bin/curl/curl.exe。", source=DOWNLOAD_PAGE)
    marker = "\n__WINBOX_EFFECTIVE_URL__="
    try:
        result = subprocess.run(
            [curl, "--disable", "--silent", "--show-error", "--fail", "--location",
             "--proto", "=https", "--proto-redir", "=https", "--max-redirs", "5",
             "--max-time", str(REQUEST_TIMEOUT), "--max-filesize", str(MAX_PAGE_BYTES),
             "--user-agent", USER_AGENT, "--write-out", marker + "%{url_effective}", DOWNLOAD_PAGE],
            capture_output=True, timeout=REQUEST_TIMEOUT + 5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            reason = result.stderr.decode("utf-8", errors="replace").strip()[:400]
            raise ValueError(f"curl 请求失败（退出码 {result.returncode}）：{reason}")
        page, found, final_url = result.stdout.decode("utf-8-sig").rpartition(marker)
        if not found or not page.strip():
            raise ValueError("官网返回了空页面或缺少最终地址。")
        final = urllib.parse.urlsplit(final_url.strip())
        if (final.scheme.lower() != "https" or final.netloc.lower() not in
                {"veracrypt.io", "www.veracrypt.io", "veracrypt.fr", "www.veracrypt.fr"}):
            raise ValueError("官网跳转到了未识别的地址，停止解析。")
        if len(page.encode("utf-8")) > MAX_PAGE_BYTES:
            raise ValueError("官网页面超过大小限制，停止解析。")
        return parse_windows_installer(page)
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        fail(f"读取 VeraCrypt 官网失败：{error}", source=DOWNLOAD_PAGE)


def main() -> None:
    """脚本入口。

    解析 VeraCrypt 官网当前 Windows EXE 安装链接，
    输出 JSON 给 WinBox 下载引擎。
    """
    info = fetch_windows_release()
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": info["version"],
            "url": info["url"],
            "filename": info["filename"],
            "architecture": "universal",
            "source": DOWNLOAD_PAGE,
            "notes": "VeraCrypt 官网当前列出的 Windows EXE 安装包；适用架构以官网为准。",
        }
    )


if __name__ == "__main__":
    main()
