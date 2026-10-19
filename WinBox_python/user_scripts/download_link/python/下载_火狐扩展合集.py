"""通过 Mozilla 官方接口读取火狐扩展合集的版本和下载地址。"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import urllib.error
import urllib.request
from urllib.parse import unquote, urlsplit

SOFTWARE_NAME = "火狐扩展合集"
ADDON_HOST = "https://addons.mozilla.org/api/v5/addons/addon/"
USER_AGENT = "WinBox/1.0"
REQUEST_TIMEOUT = 8
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_WORKERS = 4

EXTENSIONS = [
    ('privacy-badger17', '隐私保护扩展 Privacy Badger'),
    ('ublock-origin', '广告过滤扩展 uBlock Origin'),
    ('noscript', '脚本白名单扩展 NoScript'),
    ('single-file', '网页整页保存扩展 Single File'),
    ('user-agent-string-switcher', 'UA 切换扩展 User-Agent Switcher'),
    ('free-download-manager-addon', 'FDM 扩展 Free Download Manager'),
    ('tonec-idm-integration-module', 'IDM 扩展 Internet Download Manager'),
    ('traduzir-paginas-web', '网页翻译扩展 TWP - Translate Web Pages'),
]


def output_json(payload: dict, exit_code: int = 0) -> None:
    """输出既有 JSON 协议，供检测器解析，不下载扩展文件。"""
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    raise SystemExit(exit_code)


def fetch_json(url: str) -> dict:
    """按宿主指定的代理通道读取官方接口，限制响应大小并正常校验证书。"""
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    # 每个请求独立 opener，避免并发修改 urllib 全局 opener。
    with urllib.request.build_opener().open(request, timeout=REQUEST_TIMEOUT) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("官方接口响应过大，请稍后重试")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise ValueError("官方接口未返回有效数据，可能返回了网站验证页面") from error
    if not isinstance(data, dict):
        raise ValueError("官方接口返回格式异常")
    return data


def addon_download(data: dict, display_name: str) -> tuple[dict, str]:
    """校验公开版本和官方下载地址，保持既有合集下载项结构。"""
    if data.get("is_disabled"):
        raise ValueError("该扩展已被停用")
    current = data.get("current_version")
    if not isinstance(current, dict):
        raise ValueError("该扩展暂无可下载的公开版本")
    version = current.get("version")
    file_data = current.get("file")
    if not isinstance(version, str) or not version.strip() or not isinstance(file_data, dict):
        raise ValueError("官方接口缺少版本或文件信息")
    url = file_data.get("url")
    if not isinstance(url, str):
        raise ValueError("官方接口缺少下载地址")
    parsed = urlsplit(url)
    filename = unquote(parsed.path.rsplit("/", 1)[-1])
    if (
        parsed.scheme != "https" or parsed.hostname != "addons.mozilla.org"
        or parsed.username or parsed.password or parsed.port not in (None, 443)
        or not parsed.path.startswith("/firefox/downloads/file/")
        or not filename.lower().endswith(".xpi")
        or any(char in filename for char in '/\\\x00\r\n')
    ):
        raise ValueError("官方接口返回了无效的扩展下载地址")
    return {"url": url, "filename": filename, "name": display_name}, version.strip()


def query_extension(extension: tuple[str, str]) -> tuple[dict | None, str, dict | None]:
    """读取一个扩展；单项失败保留原因，其他扩展仍继续。"""
    slug, display_name = extension
    try:
        item, version = addon_download(fetch_json(ADDON_HOST + slug + "/"), display_name)
        return item, version, None
    except urllib.error.HTTPError as error:
        reason = f"官方接口返回 HTTP {error.code}"
    except (urllib.error.URLError, OSError, ValueError) as error:
        reason = str(error)
    return None, "", {"name": display_name, "slug": slug, "error": reason}


def main() -> None:
    """并发读取扩展列表，保留列表顺序、部分成功和失败退出码语义。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    parser.parse_args()
    downloads = []
    versions = []
    failures = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for item, version, failure in pool.map(query_extension, EXTENSIONS):
            if failure:
                failures.append(failure)
            else:
                downloads.append(item)
                versions.append(version)
    if not downloads:
        output_json({
            "success": False, "name": SOFTWARE_NAME,
            "error": "全部扩展信息获取失败，请检查下方连接或接口原因。",
            "search_failures": failures,
        }, 1)
    notes = [f"成功获取 {len(downloads)}/{len(EXTENSIONS)} 个扩展的下载链接。"]
    if failures:
        notes.append("以下扩展获取失败（已跳过）：" + "；".join(
            f"{entry['name']}：{entry['error']}" for entry in failures
        ))
    output_json({
        "success": True, "name": SOFTWARE_NAME,
        "version": max(versions), "downloads": downloads,
        "architecture": "all", "source": ADDON_HOST,
        "notes": " ".join(notes), "search_failures": failures,
    })


if __name__ == "__main__":
    main()
