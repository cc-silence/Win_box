"""获取指定 Windows 版本最新月度累积更新的下载链接。

通用脚本，支持所有 Windows 10/11 版本。通过 --version 和 --arch 参数
指定目标系统，从 Microsoft Update Catalog 搜索当月累积更新。
优先获取 .msu 格式，若微软仅提供 .cab 则降级获取 .cab。

参数：
    --version  Windows 版本标识，例如 "Windows 10 21H2"、"Windows 11 22H2"
    --arch     架构，x64 或 x86，默认 x64

示例：
    python 下载Windows更新.py --version "Windows 10 1607" --arch x86
    python 下载Windows更新.py --version "Windows 11 24H2"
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
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import BinaryIO, Dict, List, Tuple


# ==================== 配置区 ====================
CATALOG_SEARCH_URL = "https://www.catalog.update.microsoft.com/Search.aspx"
CATALOG_DIALOG_URL = "https://www.catalog.update.microsoft.com/DownloadDialog.aspx"
SUPPORT_KB_URL = "https://support.microsoft.com/help/{kb}"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
# VersionChecker 对整个脚本进程只有 30 秒上限。Catalog 无响应时必须在进程级超时前
# 返回可读 JSON，不能让一个请求占满预算后被外层强制终止。
REQUEST_TIMEOUT = 12
ALLOW_INSECURE_SSL_FALLBACK = True


class NetworkRequestError(RuntimeError):
    """可由调用方决定是否继续尝试备用请求的网络错误。"""


# Microsoft Release Health 页面公布的各 Windows 发布版本基础 Build。
# Build 仅作为下载结果和安装包核验元数据，Catalog 标题缺少 Build 时不能据此排除。
UPDATE_TARGETS = {
    "Windows 10 1607": {"product": "Windows 10", "release": "1607", "build": "14393", "architectures": {"x64", "x86"}},
    "Windows 10 1809": {"product": "Windows 10", "release": "1809", "build": "17763", "architectures": {"x64", "x86"}},
    "Windows 10 21H2": {"product": "Windows 10", "release": "21H2", "build": "19044", "architectures": {"x64", "x86"}},
    "Windows 10 22H2": {"product": "Windows 10", "release": "22H2", "build": "19045", "architectures": {"x64", "x86"}},
    "Windows 11 22H2": {
        "product": "Windows 11", "release": "22H2", "build": "22621", "architectures": {"x64"},
        "support_history": "https://support.microsoft.com/en-US/servicing/os/windows-11/2022/09/windows-11-version-22h2-update-history",
    },
    "Windows 11 23H2": {
        "product": "Windows 11",
        "release": "23H2",
        "build": "22631",
        "architectures": {"x64"},
        # Catalog 的产品关键词搜索在部分代理链路会长时间无响应；Support 更新历史页
        # 按时间列出官方 KB，可先定位 KB 再缩小为 Catalog 精确查询。
        "support_history": "https://support.microsoft.com/en-US/servicing/os/windows-11/2023/09/windows-11-version-23h2-update-history",
    },
    "Windows 11 24H2": {
        "product": "Windows 11", "release": "24H2", "build": "26100", "architectures": {"x64"},
        "support_history": "https://support.microsoft.com/en-US/servicing/os/windows-11/2024/09/windows-11-version-24h2-update-history",
    },
    "Windows 11 25H2": {
        "product": "Windows 11", "release": "25H2", "build": "26200", "architectures": {"x64"},
        "support_history": "https://support.microsoft.com/en-US/servicing/os/windows-11/2025/07/windows-11-version-25h2-update-history",
    },
}


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """以 UTF-8 字节流输出 WinBox 可解析的 JSON。

    Windows 下脚本可能由无控制台宿主或被关闭的文本 stdout 调用，直接 print() 会触发
    ``OSError: [Errno 22] Invalid argument``。写入 stdout.buffer 可绕过文本层的代码页和句柄
    包装问题；调用方仍按 UTF-8 捕获 JSON。
    """
    output = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    try:
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
    except (AttributeError, OSError):
        # 源码调试器可能提供没有 buffer 的文本流；保留兼容输出路径。
        sys.stdout.write(output.decode("utf-8"))
        sys.stdout.flush()
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON。"""
    payload: Dict[str, object] = {"success": False, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def is_certificate_error(error: urllib.error.URLError) -> bool:
    """判断 urllib 错误是否属于本机证书链校验失败。"""
    return "CERTIFICATE_VERIFY_FAILED" in str(error)


def socks_proxy_for_request(request: urllib.request.Request) -> str:
    """读取本次请求的 SOCKS 通道，遵守主程序注入的代理和直连规则。

    参数是待发送请求；返回 SOCKS URL 或空字符串，不切换通道、不联网。
    """
    host = urllib.parse.urlsplit(request.full_url).hostname or ""
    if urllib.request.proxy_bypass(host):
        return ""
    proxies = urllib.request.getproxies()
    proxy = proxies.get(request.type) or proxies.get("all", "")
    if urllib.parse.urlsplit(proxy).scheme.lower() in ("socks4", "socks4a", "socks5", "socks5h"):
        return proxy
    return ""


def urlopen_via_socks(request: urllib.request.Request, proxy: str) -> BinaryIO:
    """用内置 curl 经 SOCKS 发送 GET/POST，返回可读取并关闭的响应文件。

    参数为请求和已选代理；保留请求头和表单字节，保持证书校验。
    请求有超时和 8 MiB 页面上限，不回退直连；失败关闭临时文件并抛出 URLError。
    """
    curl = os.environ.get("WINBOX_CURL", "")
    if not curl or not os.path.isfile(curl):
        raise urllib.error.URLError("SOCKS 检测缺少 WinBox 内置 curl，请重新解压完整发布包。")
    command = [
        curl, "--disable", "--silent", "--show-error", "--fail", "--location",
        "--max-redirs", "5", "--proto", "=http,https", "--proto-redir", "=http,https",
        "--connect-timeout", str(REQUEST_TIMEOUT), "--max-time", str(REQUEST_TIMEOUT),
        "--max-filesize", str(8 * 1024 * 1024), "--proxy", proxy, "--noproxy", "",
    ]
    for key, value in request.header_items():
        command.extend(["--header", f"{key}: {value}"])
    if request.data is not None:
        command.extend(["--data-binary", "@-"])
    command.extend(["--url", request.full_url])
    response = tempfile.TemporaryFile()
    try:
        result = subprocess.run(
            command, input=request.data, stdout=response, stderr=subprocess.PIPE,
            timeout=REQUEST_TIMEOUT + 1,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise urllib.error.URLError(f"SOCKS curl 请求失败（{result.returncode}）：{detail}")
        response.seek(0)
        return response
    except subprocess.TimeoutExpired as error:
        response.close()
        raise urllib.error.URLError("SOCKS curl 请求超时。") from error
    except BaseException:
        response.close()
        raise


def urlopen_with_fallback(
    request: urllib.request.Request,
    allow_failure: bool = False,
) -> Tuple[http.client.HTTPResponse | BinaryIO, bool]:
    """发送请求，证书失败时降级重试。

    参数 request 是待发送请求；allow_failure 为 True 时，网络失败改为抛出
    NetworkRequestError，让调用方继续尝试备用查询，而不是立即结束脚本。
    返回值是 ``(HTTPResponse, 是否使用不安全证书降级)``。
    副作用：会访问网络；allow_failure 为 False 时沿用旧行为，失败直接输出 JSON。
    """
    proxy = socks_proxy_for_request(request)
    if proxy:
        try:
            return urlopen_via_socks(request, proxy), False
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if allow_failure:
                raise NetworkRequestError(f"SOCKS 请求失败：{error}") from error
            fail(f"SOCKS 请求失败：{error}")
    try:
        response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT)
        return response, False
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        if ALLOW_INSECURE_SSL_FALLBACK and is_certificate_error(error):
            context = ssl._create_unverified_context()
            try:
                response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context)
                return response, True
            except (urllib.error.URLError, TimeoutError, OSError) as fallback_error:
                if allow_failure:
                    raise NetworkRequestError(f"证书降级后请求失败：{fallback_error}") from fallback_error
                fail(f"请求失败（证书降级后）：{fallback_error}")
        else:
            if allow_failure:
                raise NetworkRequestError(f"请求失败：{error}") from error
            fail(f"请求失败：{error}")


def search_catalog(query: str) -> Tuple[str, bool]:
    """搜索 Microsoft Update Catalog，返回 HTML 内容。

    参数 query 是 Catalog 搜索关键词。返回值是 HTML 文本和证书降级标记。
    副作用：访问 Microsoft Update Catalog；网络失败时抛出 NetworkRequestError，
    由 main() 决定是否继续使用不限月份的备用搜索。
    """
    encoded_q = urllib.parse.quote(query)
    url = f"{CATALOG_SEARCH_URL}?q={encoded_q}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    response, insecure_ssl = urlopen_with_fallback(request, allow_failure=True)
    try:
        html = response.read().decode("utf-8", errors="replace")
    except (TimeoutError, OSError) as err:
        raise NetworkRequestError(f"读取 Catalog 搜索结果失败：{err}") from err
    finally:
        response.close()
    return html, insecure_ssl


def fetch_latest_kb_from_support_history(target: Dict[str, object]) -> Tuple[str, bool]:
    """从指定 Windows 版本的微软更新历史页取得最新正式月度 KB。

    参数 target 来自 UPDATE_TARGETS，必须包含 support_history 和 build。返回值是
    ``(KB 编号, 是否使用不安全证书降级)``。函数只读取 Microsoft Support；页面不可用、
    结构改变或没有可确认的正式条目时抛出 NetworkRequestError，由调用方回退旧的
    Catalog 搜索流程，不会修改文件或配置。
    """
    history_url = str(target.get("support_history", ""))
    if not history_url:
        raise NetworkRequestError("当前 Windows 版本未配置 Microsoft Support 更新历史页。")

    request = urllib.request.Request(history_url, headers={"User-Agent": USER_AGENT})
    response, insecure_ssl = urlopen_with_fallback(request, allow_failure=True)
    try:
        page = response.read().decode("utf-8", errors="replace")
    except (TimeoutError, OSError) as error:
        raise NetworkRequestError(f"读取 Microsoft Support 更新历史失败：{error}") from error
    finally:
        response.close()

    # 页面左侧导航以当前版本条目作为起点，后续链接按发布时间倒序排列。限定在同一个
    # <ul> 内可避免把 24H2/25H2 等相邻版本的 KB 误当成当前版本的更新。
    current_match = re.search(
        r'<li[^>]*\blearnRenderLeftNavCurrentArticle\b[^>]*>.*?</li>',
        page,
        re.IGNORECASE | re.DOTALL,
    )
    if not current_match:
        raise NetworkRequestError("Microsoft Support 更新历史页面结构已变化，未找到当前版本导航项。")
    history_items = page[current_match.end():page.find("</ul>", current_match.end())]
    if not history_items:
        raise NetworkRequestError("Microsoft Support 更新历史页面未包含版本更新条目。")

    expected_build = str(target["build"])
    for link_text in re.findall(r"<a[^>]*>(.*?)</a>", history_items, re.IGNORECASE | re.DOTALL):
        title = re.sub(r"<[^>]+>", " ", html.unescape(link_text))
        title = re.sub(r"\s+", " ", title).strip()
        title_lower = title.casefold()
        kb_match = re.search(r"\b(KB\d{6,8})\b", title, re.IGNORECASE)
        if not kb_match or expected_build not in title:
            continue
        if "preview" in title_lower or "out-of-band" in title_lower:
            continue
        return kb_match.group(1).upper(), insecure_ssl

    raise NetworkRequestError("Microsoft Support 更新历史页未找到可确认的正式月度累计更新。")


def extract_catalog_entries(
    html: str,
    target: Dict[str, object],
    arch: str,
) -> List[Dict[str, object]]:
    """从 Catalog HTML 选择精确匹配的月度累计更新。

    参数 target 来自 UPDATE_TARGETS，包含产品名和发布版本；arch 为目标架构。
    返回值按 Catalog 发布日期从新到旧排序。只接受明确属于该产品、版本和架构、
    的 Windows 累计更新，避免 .NET、Server、预览版、其他发布版本或其他架构
    混入。带外更新是否属于常规月度发布由微软 KB 发布说明单独确认。
    """
    product = str(target["product"])
    release = str(target["release"])
    # Catalog 标题的版本写法可能是 "Windows 11 Version 22H2"，也可能是
    # "Windows 11, version 23H2"，两种都必须匹配完整产品名和完整版本号。
    release_pattern = re.compile(
        rf"\b{re.escape(product)}(?:,)?\s+version\s+{re.escape(release)}\b",
        re.IGNORECASE,
    )
    architecture_pattern = re.compile(
        rf"\bfor\s+{re.escape(arch)}(?:-based)?(?:\s+systems?)?\b",
        re.IGNORECASE,
    )
    cumulative_pattern = re.compile(
        rf"\bCumulative Update for\s+{re.escape(product)}(?:,)?\s+version\s+{re.escape(release)}\b",
        re.IGNORECASE,
    )

    entries: List[Dict[str, object]] = []
    seen = set()
    for row in re.split(r"<tr[^>]*>", html, flags=re.IGNORECASE):
        guids = re.findall(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
            row,
            re.IGNORECASE,
        )
        if not guids:
            continue
        title = re.sub(r"<[^>]+>", " ", row)
        title = re.sub(r"\s+", " ", title).strip()
        title_lower = title.casefold()
        # Dynamic Cumulative Update 用于安装介质/功能更新过程，不是已运行系统的
        # 月度累计更新；.NET、预览版同样不能作为该更新项的下载结果。
        if ".net" in title_lower or "preview" in title_lower or "dynamic cumulative update" in title_lower:
            continue
        if not cumulative_pattern.search(title) or not release_pattern.search(title):
            continue
        if not architecture_pattern.search(title):
            continue
        kb_match = re.search(r"\b(KB\d{6,8})\b", title, re.IGNORECASE)
        if not kb_match:
            continue
        # Catalog 行中通常包含发布时间（例如 7/14/2026），用于候选排序，
        # 不能只凭发布日期判断是否为常规月度更新。
        published_on = datetime.min
        for date_text in re.findall(r"\b(\d{1,2}/\d{1,2}/\d{4})\b", title):
            try:
                published_on = max(published_on, datetime.strptime(date_text, "%m/%d/%Y"))
            except ValueError:
                continue
        for guid in guids:
            guid_lower = guid.lower()
            if guid_lower in seen:
                continue
            seen.add(guid_lower)
            entries.append({
                "guid": guid_lower,
                "title": title,
                "kb": kb_match.group(1).upper(),
                "published_on": published_on,
            })

    entries.sort(
        key=lambda entry: (entry["published_on"], int(str(entry["kb"])[2:])),
        reverse=True,
    )
    return entries


def fetch_support_release_title(kb_number: str) -> Tuple[str, bool]:
    """读取微软 KB 发布说明标题，用于区分月度更新、预览和带外更新。

    参数 kb_number 是 Catalog 标题中的 KB 号。函数只访问 Microsoft Support
    官方页面，返回页面 H1 标题及是否使用证书降级。页面结构或标题缺失会使
    调用方拒绝该候选，避免仅凭 Catalog 标题把 OOB 当成常规月度更新。
    """
    url = SUPPORT_KB_URL.format(kb=kb_number[2:])
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    response, insecure_ssl = urlopen_with_fallback(request)
    try:
        page = response.read().decode("utf-8", errors="replace")
    except (TimeoutError, OSError) as err:
        fail(f"读取微软 KB 发布说明超时：{err}", kb=kb_number, source=url)
    finally:
        response.close()

    title_match = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.IGNORECASE | re.DOTALL)
    if not title_match:
        return "", insecure_ssl
    title = re.sub(r"<[^>]+>", " ", title_match.group(1))
    return re.sub(r"\s+", " ", title).strip(), insecure_ssl


def is_standard_monthly_kb(release_title: str, kb_number: str) -> bool:
    """判断微软 KB 发布说明是否代表常规月度累积更新。

    标题必须包含当前候选 KB，且不能标注 Preview 或 Out-of-band。这里故意不以
    “第二个星期二”作为真值来源，因为同一天仍可能发布 .NET、驱动或其他更新。
    """
    title_lower = release_title.casefold()
    return (
        bool(release_title)
        and kb_number.casefold() in title_lower
        and "preview" not in title_lower
        and "out-of-band" not in title_lower
    )


def resolve_download_url(guid: str, kb_number: str, arch: str) -> Tuple[str, bool]:
    """通过 DownloadDialog.aspx 获取与已选 Catalog 行一致的下载链接。

    参数 guid、kb_number、arch 都来自已严格筛选的 Catalog 条目。下载对话框中
    可能出现多个附件，只有文件名同时包含相同 KB 和相同架构的 MSU/CAB 才能返回。
    微软变更页面结构或无法确认附件归属时，必须失败而不能下载不确定的文件。
    """
    body = f'updateIDs=[{{"size":0,"updateID":"{guid}","uidInfo":"{guid}"}}]'
    request = urllib.request.Request(
        CATALOG_DIALOG_URL,
        data=body.encode("utf-8"),
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    response, insecure_ssl = urlopen_with_fallback(request)
    try:
        content = response.read().decode("utf-8", errors="replace")
    except (TimeoutError, OSError) as err:
        fail(f"读取 Catalog 下载对话框响应超时：{err}", guid=guid)
    finally:
        response.close()

    candidates = []
    for url_match in re.finditer(r"https?://[^'\"\s]+?\.(?:msu|cab)", content, re.IGNORECASE):
        url = url_match.group(0)
        filename = url.rsplit("/", 1)[-1].split("?", 1)[0]
        filename_lower = filename.casefold()
        if kb_number.casefold() not in filename_lower:
            continue
        if arch.casefold() not in filename_lower:
            continue
        candidates.append(url)

    if not candidates:
        fail(
            "DownloadDialog.aspx 中未找到与所选 Catalog 条目相同 KB 和架构的 MSU/CAB。",
            guid=guid,
            kb=kb_number,
            architecture=arch,
        )

    # 同一 KB 同架构可能同时含 MSU 与 CAB，优先官方 MSU 容器。
    candidates.sort(key=lambda value: 0 if value.casefold().endswith(".msu") else 1)
    return candidates[0], insecure_ssl


def main() -> None:
    """脚本入口。

    解析 --version 和 --arch 参数，搜索 Catalog 获取下载链接。
    """
    parser = argparse.ArgumentParser(description="获取 Windows 月度累积更新下载链接")
    parser.add_argument("--version", required=True,
                        help="Windows 版本，例如 'Windows 10 21H2'、'Windows 11 24H2'")
    parser.add_argument("--arch", default=None,
                        help="架构：x64 或 x86，默认 x64")
    args = parser.parse_args()

    win_version = args.version
    arch = args.arch or "x64"
    target = UPDATE_TARGETS.get(win_version)
    if not target:
        fail(f"不支持的 Windows 版本：{win_version}。")
    if arch not in target["architectures"]:
        allowed = "、".join(sorted(target["architectures"]))
        fail(f"{win_version} 不支持 {arch}，仅支持：{allowed}。")

    # 从版本字符串中提取短名称，例如 "Windows 11 22H2" → "Win11 22H2"
    short_name = win_version.replace("Windows 10", "Win10").replace("Windows 11", "Win11")
    software_name = f"{short_name} 月度更新"

    now = datetime.now()
    year_month = f"{now.year}-{now.month:02d}"

    # 已配置 Support 历史页的版本先取得官方最新 KB，再对 Catalog 做精确 KB 查询。
    # 这避开了 Catalog 产品关键词搜索在部分代理中的长时间无响应，同时仍由 Catalog
    # 返回真正的离线安装包链接。
    entries: List[Dict[str, object]] = []
    insecure_ssl = False
    history_kb = ""
    if target.get("support_history"):
        try:
            history_kb, history_ssl = fetch_latest_kb_from_support_history(target)
            insecure_ssl = insecure_ssl or history_ssl
        except NetworkRequestError:
            # Support 页面临时不可用时保留旧搜索路径，避免单一来源故障完全阻断检测。
            history_kb = ""
        else:
            try:
                html, catalog_ssl = search_catalog(history_kb)
            except NetworkRequestError as error:
                fail(
                    f"Microsoft Update Catalog 无法查询 {history_kb}，无法获取 {win_version} {arch} 的累计更新。"
                    "请检查直连或代理是否能完整访问 catalog.update.microsoft.com。",
                    kb=history_kb,
                    retryable=False,
                    search_failures=[{"query": history_kb, "error": str(error)}],
                )
            insecure_ssl = insecure_ssl or catalog_ssl
            entries = [
                entry for entry in extract_catalog_entries(html, target, arch)
                if str(entry["kb"]).casefold() == history_kb.casefold()
            ]
            if not entries:
                fail(
                    f"Catalog 未找到与 Microsoft Support 最新 KB {history_kb} 对应的 "
                    f"{win_version} {arch} 累计更新。",
                    kb=history_kb,
                )

    # 未配置或无法读取 Support 历史页的旧版本继续使用 Catalog 产品搜索。月初通常尚未
    # 发布新补丁；当月搜索正常返回但没有候选时，继续查不限月份的结果，回退到最近一个
    # 已验证的常规月度更新。网络超时说明当前 Catalog 通道不可用，不能重复请求拖慢批量检测。
    current_month_query = f"{win_version} {arch} {year_month} Cumulative Update"
    fallback_query = f"{win_version} {arch} Cumulative Update"
    search_failures = []
    query = fallback_query
    if not entries:
        for candidate_query in (current_month_query, fallback_query):
            query = candidate_query
            try:
                html, search_ssl = search_catalog(candidate_query)
            except NetworkRequestError as error:
                search_failures.append({"query": candidate_query, "error": str(error)})
                break
            insecure_ssl = insecure_ssl or search_ssl
            entries = extract_catalog_entries(html, target, arch)
            if entries:
                break

    if not entries:
        if search_failures:
            fail(
                f"Microsoft Update Catalog 搜索失败，无法获取 {win_version} {arch} 的累计更新。"
                "请检查直连或代理是否能完整访问 catalog.update.microsoft.com。",
                query=query,
                search_failures=search_failures,
                retryable=False,
            )
        fail(
            f"未找到可确认属于 {win_version} {arch} 的累计更新候选。",
            query=query,
        )

    # Catalog 无法从标题可靠区分 OOB 和常规月度更新。逐个读取微软 KB 正式
    # 发布说明，只有明确未标注 Preview/OOB 的候选才可作为月度更新下载。
    selected = None
    rejected = []
    for candidate in entries:
        candidate_kb = str(candidate["kb"])
        release_title, support_ssl = fetch_support_release_title(candidate_kb)
        insecure_ssl = insecure_ssl or support_ssl
        if is_standard_monthly_kb(release_title, candidate_kb):
            selected = candidate
            break
        rejected.append({"kb": candidate_kb, "release_title": release_title})

    if selected is None:
        fail(
            f"未找到经微软 KB 发布说明确认的 {win_version} {arch} 常规月度累计更新。",
            rejected=rejected,
        )

    guid = str(selected["guid"])
    matched_title = str(selected["title"])
    kb_number = str(selected["kb"])
    download_url, url_ssl = resolve_download_url(guid, kb_number, arch)
    insecure_ssl = insecure_ssl or url_ssl

    filename = download_url.split("/")[-1].split("?")[0]
    published_on = selected["published_on"]
    # 已停止支持的版本可能没有当月补丁。界面版本必须反映 Catalog 实际条目的
    # 发布月份，不能把本机当前日期误写成更新版本。
    version = published_on.strftime("%Y.%m") if published_on != datetime.min else kb_number

    # 判断文件格式
    fmt = "msu" if filename.endswith(".msu") else "cab"
    notes = f"{win_version} {arch} 月度累积更新，来自 Microsoft Update Catalog。"
    if published_on != datetime.min:
        notes += f" Catalog 发布日期：{published_on.strftime('%Y-%m-%d')}。"
    if fmt == "cab":
        notes += " 格式为 .cab，可通过 DISM 命令安装。"
    if insecure_ssl:
        notes += " 本机证书链校验失败，已降级重试。"

    output_json(
        {
            "success": True,
            "name": software_name,
            "version": version,
            "url": download_url,
            "filename": filename,
            "architecture": arch,
            "source": "https://www.catalog.update.microsoft.com/",
            "kb": kb_number,
            "catalog_title": matched_title,
            "target": {
                "product": target["product"],
                "release": target["release"],
                "build": target["build"],
                "architecture": arch,
            },
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
