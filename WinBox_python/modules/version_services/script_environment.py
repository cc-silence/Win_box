"""脚本执行环境和诊断信息工具。

主要作用：为用户脚本构造网络环境变量、注入 WINBOX_CURL，并生成代理诊断错误。

输入参数：环境变量字典、配置管理器、错误文本和诊断字典。

返回值：返回环境变量字典、代理描述或错误提示字符串。

副作用：只修改传入的环境变量副本，不启动进程、不修改系统环境、不操作 UI。
"""

import os

from modules.config_manager import BASE_DIR
from modules.network_policy import (
    CHANNEL_PRIMARY_PROXY,
    NetworkChannel,
    env_for_channel,
    system_proxy_url,
    winbox_http_url,
)
from modules.version_services.script_output import parse_script_output


def inject_winbox_curl_env(env):
    """向脚本子进程环境注入 WinBox 内置 curl 路径。

    参数 env 是调用方准备好的环境变量字典；未指定时复制当前进程环境。
    返回值始终是可传给 subprocess 的环境变量字典，其中 WINBOX_CURL 指向
    WinBox 内置 curl；资源缺失时才回退为系统 curl 命令名。
    副作用：只修改传入字典或新建的环境副本，不修改系统环境变量。
    """

    if env is None:
        env = os.environ.copy()
    builtin_curl = BASE_DIR / "bin" / "curl" / "curl.exe"
    if builtin_curl.is_file():
        env["WINBOX_CURL"] = str(builtin_curl.resolve())
    else:
        env["WINBOX_CURL"] = "curl"
    # 源码环境直接调用本机 Python；强制 UTF-8，保证主程序按 UTF-8 读取 JSON 时中文不乱码。
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def build_winbox_proxy_env(config_manager):
    """按 WinBox 代理设置构造脚本进程环境。旧接口仅构造 HTTP 环境，SOCKS 由执行器统一转接。"""

    if config_manager is None:
        return None
    url = winbox_http_url()
    if not url:
        return None
    return env_for_channel(NetworkChannel(CHANNEL_PRIMARY_PROXY, "WinBox代理", url))


def _proxy_address_label(proxy):
    """返回不含账号密码的代理描述，无效端口不使诊断崩溃。"""
    from urllib.parse import urlsplit
    if not proxy:
        return "无"
    try:
        parsed = urlsplit(proxy)
        host = parsed.hostname or "?"
        if ":" in host:
            host = "[" + host + "]"
        return f"{parsed.scheme}://{host}:{parsed.port}"
    except ValueError:
        return "代理地址无效，请检查地址与端口"


def detect_system_proxy():
    """返回系统代理的脱敏描述，不输出凭据。"""
    return _proxy_address_label(system_proxy_url())


def display_script_error(error):
    """将脚本 JSON 失败结果压缩为适合界面展示的一行错误。

    参数：error 是脚本标准输出、异常文本或已有诊断字符串。
    返回值：普通用户可读的单行原因；合法 JSON 时只保留 error 和首个搜索失败详情。
    副作用：无，只解析字符串，不修改网络、配置或界面状态。
    """
    text = str(error or "").strip()
    payload = parse_script_output(text)
    if not isinstance(payload, dict) or payload.get("success") is not False:
        return text or "未知错误"
    message = str(payload.get("error", "脚本返回失败") or "脚本返回失败").strip()
    failures = payload.get("search_failures")
    if isinstance(failures, list) and failures:
        first = failures[0]
        if isinstance(first, dict):
            detail = str(first.get("error", "") or "").strip()
            if detail:
                return f"{message} 原因：{detail}"
    return message


def format_diagnostic_error(original_error, diagnostic):
    """生成带网络通道诊断的简洁错误消息。

    参数：original_error 是最后一次脚本失败输出；diagnostic 保存各通道执行结果。
    返回值：可直接显示在检测结果区的多行文本。
    副作用：无。脚本输出为 JSON 时会提取其中的 error，避免重复显示完整 JSON。
    """

    lines = [display_script_error(original_error)]
    lines.append(f"【诊断】系统代理: {diagnostic.get('system_proxy', '?')}")
    for label, url, error in diagnostic.get("routes", []):
        address = _proxy_address_label(url)
        lines.append(f"  {label}: {display_script_error(error)} ({address})")
    return "\n".join(lines)
