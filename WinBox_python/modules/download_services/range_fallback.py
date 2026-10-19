"""下载范围兼容策略：仅在失败证据明确时降为单连接。"""

import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

STREAM_FLAG = "winbox-single-stream"


def single_stream_options():
    """返回同一资源从头下载所需选项，不修改全局下载配置。"""
    return {
        STREAM_FLAG: True, "split": "1", "max-connection-per-server": "1",
        "continue": "false", "always-resume": "false",
        "remove-control-file": "true", "allow-overwrite": "true",
        "auto-file-renaming": "false",
    }


def explicit_range_failure(status):
    """识别下载器明确报告的不支持续传或范围不匹配，排除普通网络错误。"""
    message = str(status.get("errorMessage", "")).lower()
    return str(status.get("errorCode", "")) == "8" or any(
        text in message for text in (
            "invalid range header", "range is not supported",
            "does not support resume", "cannot resume",
            "range not satisfiable", "total length mismatch", "file size mismatch",
        )
    )


def annotate_range_failure(rpc, status):
    """后台补充范围失败证据；普通下载零额外请求，未知错误保持原样。

    aria2 有时仅报告 Download aborted。此时只按原代理和请求头请求一个字节；
    服务器明确返回整份文件才认定不支持范围，超时和连接错误不能作为降级证据。
    """
    if status.get("status") != "error":
        return status
    result = dict(status)
    if explicit_range_failure(status):
        result["_winbox_range_incompatible"] = True
        return result
    try:
        total_length = int(status.get("totalLength") or 0)
    except (TypeError, ValueError):
        return result
    if (str(status.get("errorCode", "")) != "1"
            or "download aborted" not in str(status.get("errorMessage", "")).lower()
            or total_length <= 1):
        return result
    try:
        options = rpc.get_option(status["gid"])
        if options.get("remove-control-file") == "true":
            return result
        detail = rpc.tell_status(status["gid"], keys=["files"])
        files = detail.get("files") or []
        if len(files) != 1:
            return result
        uris = files[0].get("uris") or []
        if not uris:
            return result
        url = uris[0].get("uri", "")
        scheme = urlsplit(url).scheme
        if scheme not in ("https", "http"):
            return result
        proxy = options.get(scheme + "-proxy") or options.get("all-proxy", "")
        # 空 ProxyHandler 明确直连，不回退读取系统代理。
        opener = build_opener(ProxyHandler({scheme: proxy} if proxy else {}))
        headers = {"User-Agent": options.get("user-agent", "aria2/1.37.0")}
        for header in options.get("header", []) or []:
            name, sep, value = header.partition(":")
            if sep:
                headers[name.strip()] = value.strip()
        if options.get("referer"):
            headers["Referer"] = options["referer"]
        headers["Range"] = "bytes=1-1"
        headers["Accept-Encoding"] = "identity"
        with opener.open(Request(url, headers=headers), timeout=5) as response:
            # 206 才是接受范围请求；200 且无 Content-Range 为完整响应。
            if response.status == 200 and not response.headers.get("Content-Range"):
                result["_winbox_range_incompatible"] = True
            elif response.status == 206:
                match = re.fullmatch(r"bytes 1-1/(\d+)", response.headers.get("Content-Range", ""))
                if match and int(match.group(1)) != total_length:
                    result["_winbox_range_incompatible"] = True
    except HTTPError as error:
        if error.code == 416:
            result["_winbox_range_incompatible"] = True
        else:
            result["_winbox_range_probe_error"] = "HTTP " + str(error.code)
    except (URLError, OSError, ValueError, TypeError, RuntimeError, ConnectionError) as error:
        # 此检查不能覆盖最初下载错误，也不能将代理故障误判为分段不兼容。
        result["_winbox_range_probe_error"] = type(error).__name__
    return result
