"""获取 VMware Workstation 第三方中文语言包的独立下载信息。

此脚本只下载 Hermione027 发布的 ``zh_CN.zip``，不会修改 VMware 安装目录、用户配置或
系统设置。当前 Release 的适用 VMware 版本从仓库 README 读取并显示给用户，安装前仍需
由用户自行确认实际 VMware 版本是否匹配。
"""

from __future__ import annotations

import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


SOFTWARE_NAME = "VMware Workstation 中文语言包"
OWNER = "Hermione027"
REPOSITORY = "VMware-Workstation-Pro-25H2-zh_CN"
ASSET_NAME = "zh_CN.zip"
USER_AGENT = "WinBox/1.0 (+https://github.com/) Python urllib"
REQUEST_TIMEOUT = 25
ALLOW_INSECURE_SSL_FALLBACK = True


def output_json(payload: dict[str, Any], exit_code: int = 0) -> None:
    """输出 WinBox 可读取的 JSON 结果。

    参数 payload 是下载检测结果，exit_code 是脚本退出码。返回值：无。
    副作用：向标准输出写入 UTF-8 JSON 并结束当前脚本，不能在此函数前输出调试信息。
    """

    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()
    os._exit(exit_code)


def fail(message: str, **extra: Any) -> None:
    """输出普通用户可理解的失败原因并结束脚本。"""

    payload: dict[str, Any] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def request_url(url: str, method: str | None = None) -> tuple[Any, bool]:
    """请求 GitHub 地址，并仅在证书链错误时使用不校验证书的重试。

    参数 url 是完整 HTTPS 地址，method 可为 HEAD 或 GET。返回值为 (响应对象, 是否降级)。
    副作用：发起网络请求；失败时输出 JSON 并终止脚本。
    """

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method=method)
    try:
        return urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT), False
    except urllib.error.HTTPError as error:
        fail(f"HTTP 请求失败 ({error.code})：{url}", source=url)
    except urllib.error.URLError as error:
        if not (ALLOW_INSECURE_SSL_FALLBACK and "CERTIFICATE_VERIFY_FAILED" in str(error)):
            fail(f"HTTP 请求失败：{error}", source=url)
        try:
            return urllib.request.urlopen(
                request,
                timeout=REQUEST_TIMEOUT,
                context=ssl._create_unverified_context(),
            ), True
        except urllib.error.HTTPError as fallback_error:
            fail(f"HTTP 请求失败(证书降级后) ({fallback_error.code})：{url}", source=url)
        except urllib.error.URLError as fallback_error:
            fail(f"HTTP 请求失败(证书降级后)：{fallback_error}", source=url)
    raise RuntimeError("网络请求未返回响应")


def latest_tag() -> tuple[str, bool]:
    """通过 releases/latest 的 HEAD 跳转获取语言包最新 Release 标签。

    返回值为 (标签, 是否使用证书降级)。副作用：访问 GitHub 页面，不调用 GitHub API，
    从而避免未认证 API 的频率限制。
    """

    latest_url = f"https://github.com/{OWNER}/{REPOSITORY}/releases/latest"
    response, insecure_ssl = request_url(latest_url, method="HEAD")
    match = re.search(r"/releases/tag/([^/]+?)/?$", response.geturl())
    if not match or not match.group(1).strip():
        fail("语言包 releases/latest 跳转地址不包含版本号信息。", source=latest_url)
    return urllib.parse.unquote(match.group(1).strip()), insecure_ssl


def compatible_versions() -> list[str]:
    """读取语言包 README 中声明的 VMware 适用版本。

    返回值是去重后的版本列表。副作用：读取第三方仓库 README；README 缺少明确版本时终止，
    避免把未知兼容性的资源展示为已验证可用。
    """

    readme_url = f"https://raw.githubusercontent.com/{OWNER}/{REPOSITORY}/main/README.md"
    response, _ = request_url(readme_url)
    text = response.read().decode("utf-8", errors="replace")
    versions = sorted(set(re.findall(r"VMware-Workstation-Pro-([0-9A-Za-z]+)", text)))
    if not versions:
        fail("语言包 README 未声明可兼容的 VMware 版本。", source=readme_url)
    return versions


def main() -> None:
    """解析最新语言包 Release 并输出单文件下载结果。

    返回值：无。副作用：访问第三方 GitHub 仓库并输出 ZIP 下载地址，不会安装或解压语言包。
    """

    tag, insecure_ssl = latest_tag()
    versions = compatible_versions()
    url = f"https://github.com/{OWNER}/{REPOSITORY}/releases/download/{urllib.parse.quote(tag, safe='')}/{ASSET_NAME}"
    # 下载目录按软件项分开，VMware 更新脚本无法读取本次检测结果。把 README 明确声明的
    # 兼容版本写进保存文件名，更新时才能离线、安全地判断 ZIP 是否适用于主安装包。
    compatibility_token = "+".join(versions)
    notes = (
        f"第三方资源，仅下载不自动安装。Release：{tag}；README 声明适用于 VMware "
        f"Workstation {', '.join(versions)}。安装前请确认版本匹配并自行备份。"
    )
    if insecure_ssl:
        notes += " Release 查询因本机证书链问题使用了证书降级重试。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": tag,
            "url": url,
            "filename": f"VMware-Workstation-zh_CN-{compatibility_token}--{tag}.zip",
            "architecture": "x64",
            "source": f"https://github.com/{OWNER}/{REPOSITORY}/releases/tag/{tag}",
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
