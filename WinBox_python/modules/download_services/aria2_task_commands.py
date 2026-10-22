"""aria2 任务命令和动态限速服务。

主要作用：封装单个任务的 RPC 命令、aria2 选项过滤和总限速按任务均分规则。
不管理 aria2c.exe 生命周期、不保存页面状态、不发射 Qt 信号；Aria2Downloader 负责这些
运行时协调职责，并将 RPC 错误通过传入的回调显示给用户。
"""

from modules.http_socks_bridge import ProxyBridgePool
from modules.network_messages import download_attempt_message

from modules.download_services.aria2_process import format_overall_download_limit
from modules.download_services.compatibility_mode import effective_total_download_limit_mbps


class Aria2TaskCommandService:
    """处理 aria2 下载任务命令与动态限速状态。"""

    def __init__(self, download_manager, report_error, report_network=None):
        """初始化命令服务，不执行 RPC。

        参数：download_manager 读取 download.ini；report_error 接收用户可读错误文本。
        返回值：无。副作用：仅保存依赖和本轮已应用限速状态。
        """

        self._proxy_bridges = ProxyBridgePool()
        self._download_manager = download_manager
        self._report_error = report_error
        self._report_network = report_network
        self._total_download_limit_bps = 0
        # None 表示本轮 aria2 进程尚未写过动态限速。不限速的首次任务无需 changeOption("0").
        self._applied_task_download_limit_bps = None

    @staticmethod
    def build_options(task):
        """根据 DownloadTask 生成 aria2.addUri 所需参数。

        参数：task 是包含文件名、目录和页面内部选项的 DownloadTask。
        返回值：仅包含 aria2 支持字段的普通字典。
        副作用：无。以 ``winbox-`` 开头的页面内部字段必须过滤，不能传给 aria2。
        """

        options = {}
        if task.filename:
            options["out"] = task.filename
        if task.save_dir:
            options["dir"] = str(task.save_dir)
        options.update(
            {
                key: value
                for key, value in (task.options or {}).items()
                if not str(key).startswith("winbox-")
            }
        )
        return options

    def submit(self, rpc, task):
        """向 aria2 提交任务并返回 GID。

        参数：rpc 是已就绪 Aria2RpcClient；task 是待提交任务。
        返回值：aria2 分配的 GID。副作用：执行一次 addUri RPC；异常交给调用方按引擎状态处理。
        """

        self.report_network(task)
        options = self.build_options(task)
        try:
            if (task.options or {}).get('winbox-network-channel', 'direct') == 'direct' and not any(
                    options.get(key) for key in ('http-proxy', 'https-proxy', 'all-proxy')):
                endpoint = self._proxy_bridges.direct_proxy()
                if endpoint:
                    options.update({'http-proxy': endpoint, 'https-proxy': endpoint,
                                    'proxy-method': 'tunnel'})
            for key in ("http-proxy", "https-proxy", "all-proxy"):
                if options.get(key):
                    options[key] = self._proxy_bridges.http_proxy(options[key])
        except (OSError, ValueError) as error:
            raise RuntimeError(f"联网通道初始化失败：{error}") from error
        return rpc.add_uri(task.url, options)

    def report_network(self, task):
        """开始、重试或恢复下载时报告真实代理，不在轮询时重复报告。"""
        if self._report_network is not None:
            message = download_attempt_message(task.options or {}, task.url)
            self._report_network(task.software_id, message, "info")

    def close_proxy_bridges(self):
        """下载引擎停止时释放代理；任务仍保存原始地址以便重启。"""
        self._proxy_bridges.close()

    @staticmethod
    def pause(rpc, task):
        """请求 aria2 强制暂停任务；成功后的本地状态由调用方更新。"""

        return rpc.pause(task.gid, force=True)

    @staticmethod
    def resume(rpc, task):
        """请求 aria2 恢复任务；成功后的本地状态由调用方更新。"""

        return rpc.unpause(task.gid)

    @staticmethod
    def remove(rpc, task):
        """请求 aria2 强制移除任务；任务字典和信号由调用方维护。"""

        return rpc.remove(task.gid, force=True)

    def load_configured_total_download_limit(self):
        """从 download.ini 读取总下载限速到内存。

        返回值：无。副作用：更新本服务的总限速数值，不发送 RPC。
        """

        config = self._download_manager.load()
        limit_mbps = effective_total_download_limit_mbps(config)
        self._total_download_limit_bps = int(format_overall_download_limit(limit_mbps))

    def set_total_download_limit_mbps(self, limit_mbps):
        """设置内存中的总下载限速，调用方随后应执行 rebalance()。"""

        try:
            normalized_limit = max(0.0, float(limit_mbps))
        except (TypeError, ValueError):
            normalized_limit = 0.0
        self._total_download_limit_bps = int(format_overall_download_limit(normalized_limit))

    def rebalance(self, rpc, tasks, is_no_longer_mutable):
        """把总限速均分给 active/waiting 任务并核验 aria2 实际选项。

        参数：rpc 是已就绪客户端；tasks 是所有 DownloadTask；is_no_longer_mutable 用于确认
        changeOption 被拒绝的任务是否已结束。返回值：True 表示限速已生效或无需设置。
        副作用：调用 changeOption/getOption，并在失败时通过 report_error 反馈；不修改任务状态。
        """

        active_tasks = [
            task for task in tasks
            if task.status in ("active", "waiting") and task.gid
        ]
        if not active_tasks:
            self._applied_task_download_limit_bps = None
            return True
        if rpc is None:
            self._report_error("下载引擎未就绪，无法应用总下载限速。")
            return False

        if not self._total_download_limit_bps and self._applied_task_download_limit_bps is None:
            return True
        if not self._total_download_limit_bps:
            try:
                for task in active_tasks:
                    try:
                        rpc.change_option(task.gid, {"max-download-limit": "0"})
                    except RuntimeError:
                        if is_no_longer_mutable(task):
                            continue
                        raise
                self._applied_task_download_limit_bps = None
                return True
            except (ConnectionError, RuntimeError) as exc:
                self._report_error(f"解除任务限速失败：{exc}")
                return False

        per_task_limit = max(1, self._total_download_limit_bps // len(active_tasks))
        expected_value = str(per_task_limit)
        try:
            for task in active_tasks:
                rpc.change_option(task.gid, {"max-download-limit": expected_value})
                effective_options = rpc.get_option(task.gid)
                effective_value = str(effective_options.get("max-download-limit", "")).strip()
                if effective_value != expected_value:
                    self._report_error(
                        f"{task.software_name} 限速未生效：期望 {expected_value} B/s，"
                        f"aria2 当前值为 {effective_value or '未返回'}。"
                    )
                    return False
            self._applied_task_download_limit_bps = per_task_limit
            return True
        except (ConnectionError, RuntimeError) as exc:
            self._report_error(f"应用任务限速失败：{exc}")
            return False
