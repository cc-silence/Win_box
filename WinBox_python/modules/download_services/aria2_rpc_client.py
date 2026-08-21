"""aria2 JSON-RPC 客户端。

主要作用：封装 WinBox 与本机 aria2 RPC 的底层 HTTP 通信。

输入参数：初始化时传入 RPC host、port 和可选 secret；公开方法传入 aria2
所需的 gid、URI、options 等参数。

返回值：公开方法直接返回 aria2 原生 RPC 结果，例如 gid、状态字典或统计字典。

副作用：会向本机 aria2 RPC 地址发起 HTTP 请求，不修改 UI、不写配置、不管理进程。

注意：RPC 必须直连 127.0.0.1/localhost，因此本模块显式禁用 urllib 代理，避免
用户开启系统代理或环境变量代理后，本机 RPC 被代理软件转发导致连接失败。
"""

import json
import socket
import urllib.error
import urllib.request
from threading import Lock


# 单次 RPC 调用超时（秒）。保持与拆分前 aria2_downloader.py 行为一致。
RPC_TIMEOUT = 15


def _rpc_request(method, params=None, request_id=1):
    """构建 JSON-RPC 2.0 请求字典。"""

    body = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
    }
    if params is not None:
        body["params"] = params
    return body


class Aria2RpcClient:
    """JSON-RPC 客户端，封装 aria2 RPC 接口的底层 HTTP 调用。"""

    def __init__(self, host="127.0.0.1", port=6800, secret=""):
        """初始化 RPC 客户端。

        参数：host/port 是 aria2 RPC 监听地址；secret 是 aria2 RPC token。
        副作用：创建一个禁用代理的 urllib opener，不立即发起网络请求。
        """

        self.host = host
        self.port = port
        self.secret = secret
        self._url = f"http://{host}:{port}/jsonrpc"
        self._request_id = 0
        self._lock = Lock()
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _call(self, method, params=None):
        """通用 RPC 调用，自动注入 token 并递增请求 ID。"""

        self._request_id += 1
        rid = self._request_id

        call_params = []
        if self.secret:
            call_params.append(f"token:{self.secret}")
        if params:
            call_params.extend(params)

        payload = _rpc_request(method, call_params, rid)
        data = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(
            self._url,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            with self._lock:
                with self._opener.open(req, timeout=RPC_TIMEOUT) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # HTTPError 是 URLError 的子类。aria2 拒绝参数时会返回 HTTP 400；若先按
            # URLError 处理，界面会错误显示为“RPC 连接失败”，掩盖实际请求参数问题。
            body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            try:
                error_payload = json.loads(body).get("error", {})
                detail = error_payload.get("message", body)
            except (json.JSONDecodeError, AttributeError):
                detail = body
            raise RuntimeError(
                f"RPC HTTP 错误 [{exc.code}]：{detail.strip() or exc.reason}"
            ) from exc
        except (urllib.error.URLError, socket.timeout, OSError) as exc:
            raise ConnectionError(f"RPC 连接失败：{exc}") from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"RPC 响应解析失败：{exc}") from exc

        if "error" in result:
            err = result["error"]
            msg = err.get("message", "未知 RPC 错误")
            code = err.get("code", -1)
            raise RuntimeError(f"RPC 错误 [{code}]：{msg}")
        return result.get("result")

    def add_uri(self, uri, options=None, position=None):
        """添加 URI 下载任务，返回 aria2 分配的 gid。"""

        uris = [uri] if isinstance(uri, str) else list(uri)
        params = [uris]
        if options:
            params.append(options)
        elif position is not None:
            params.append({})
        if position is not None:
            params.append(position)
        return self._call("aria2.addUri", params)

    def remove(self, gid, force=False):
        """移除下载任务。"""

        method = "aria2.forceRemove" if force else "aria2.remove"
        return self._call(method, [gid])

    def pause(self, gid, force=False):
        """暂停下载任务。"""

        method = "aria2.forcePause" if force else "aria2.pause"
        return self._call(method, [gid])

    def pause_all(self, force=False):
        """暂停所有下载。"""

        method = "aria2.forcePauseAll" if force else "aria2.pauseAll"
        return self._call(method)

    def unpause(self, gid):
        """恢复下载任务。"""

        return self._call("aria2.unpause", [gid])

    def unpause_all(self):
        """恢复所有暂停的下载。"""

        return self._call("aria2.unpauseAll")

    def tell_status(self, gid, keys=None):
        """查询指定任务状态。"""

        params = [gid]
        if keys:
            params.append(keys)
        return self._call("aria2.tellStatus", params)

    def tell_active(self, keys=None):
        """获取当前活跃任务列表。"""

        params = []
        if keys:
            params.append(keys)
        return self._call("aria2.tellActive", params)

    def tell_waiting(self, offset=0, num=100, keys=None):
        """获取等待队列任务列表。"""

        params = [offset, num]
        if keys:
            params.append(keys)
        return self._call("aria2.tellWaiting", params)

    def tell_stopped(self, offset=0, num=100, keys=None):
        """获取已停止任务列表。"""

        params = [offset, num]
        if keys:
            params.append(keys)
        return self._call("aria2.tellStopped", params)

    def get_global_stat(self):
        """获取全局统计信息。"""

        return self._call("aria2.getGlobalStat")

    def change_position(self, gid, pos, how="POS_SET"):
        """调整任务在队列中的位置。"""

        return self._call("aria2.changePosition", [gid, pos, how])

    def purge_download_result(self):
        """清除已完成/已移除的任务记录。"""

        return self._call("aria2.purgeDownloadResult")

    def get_version(self):
        """获取 aria2 版本信息。"""

        return self._call("aria2.getVersion")

    def shutdown(self):
        """正常关闭 aria2。"""

        return self._call("aria2.shutdown")

    def force_shutdown(self):
        """强制关闭 aria2。"""

        return self._call("aria2.forceShutdown")

    def get_uris(self, gid):
        """获取任务 URI 列表。"""

        return self._call("aria2.getUris", [gid])

    def get_files(self, gid):
        """获取任务文件列表。"""

        return self._call("aria2.getFiles", [gid])

    def change_option(self, gid, options):
        """动态修改任务选项。"""

        return self._call("aria2.changeOption", [gid, options])

    def change_global_option(self, options):
        """动态修改 aria2 全局选项。

        参数：options 是 aria2 支持的全局选项字典，例如 max-overall-download-limit。
        返回值：aria2 原生 RPC 返回值。
        副作用：立即改变正在运行的 aria2 全局下载策略，不修改 WinBox 配置文件。
        """

        return self._call("aria2.changeGlobalOption", [options])

    def get_global_option(self):
        """读取 aria2 当前生效的全局选项。

        返回值：aria2 返回的全局选项字典。
        副作用：向本机 aria2 RPC 发起只读请求，不修改下载任务或配置文件。
        """

        return self._call("aria2.getGlobalOption")

    def get_option(self, gid):
        """获取任务当前选项。"""

        return self._call("aria2.getOption", [gid])
