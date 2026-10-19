"""下载任务数据模型。

主要作用：保存单个下载任务的运行时状态，并根据 aria2 RPC 状态更新进度、
速度、错误信息和停滞判断。

输入参数：初始化时传入下载链接、软件 ID、软件名称、文件名、保存目录、
最大重试次数和 aria2 选项。

返回值：类方法主要修改对象状态；`is_terminal()` 和 `is_stalled()` 返回布尔值。

副作用：只修改当前任务对象的内存状态，不读写文件、不操作 UI、不调用网络。

注意：该模块从 `aria2_downloader.py` 拆出，避免下载服务文件继续膨胀；外部仍
通过原 `modules.aria2_downloader` 兼容入口使用下载服务。
"""

import time


# 保留常量供旧调用方兼容；下载超时统一由 aria2 的 timeout/connect-timeout/max-tries 控制。
NO_PROGRESS_TIMEOUT_SECONDS = 120


class DownloadTask:
    """表示一个下载任务的运行时状态。

    属性：
        gid: aria2 分配的任务 ID（字符串）
        software_id: 软件项的 UUID
        software_name: 软件显示名称
        url: 下载链接
        filename: 保存文件名
        save_dir: 保存目录的绝对路径
        status: 当前状态字符串（active / waiting / paused / complete / error / removed）
        total_length: 文件总大小（字节）
        completed_length: 已完成大小（字节）
        download_speed: aria2 报告的当前速度（字节/秒）
        progress: 整数进度百分比（0-100）
        progress_percent: 浮点进度百分比
        error_message: 错误信息
        retry_count: 当前重试次数
        max_retries: 最大重试次数
        created_at: 任务创建时间，用于判断任务是否长期没有进展
        last_progress_at: 最近一次下载字节或速度变化的时间
        last_completed_length: 上一次记录的已完成字节数
    """

    __slots__ = (
        "gid", "software_id", "software_name", "url", "filename",
        "save_dir", "status", "total_length", "completed_length",
        "download_speed", "progress", "progress_percent", "error_message", "error_code",
        "retry_count", "max_retries", "options", "created_at", "engine_diagnostic",
        "last_progress_at", "last_completed_length",
        "_speed_sample", "_speed_sample_time", "_has_speed_sample", "_differential_speed",
    )

    def __init__(self, url, software_id, software_name, filename=None,
                 save_dir=None, max_retries=3, options=None):
        """初始化下载任务。

        输入参数代表一个待下载软件的基础信息和 aria2 选项。
        副作用：只初始化内存字段，不启动下载、不写配置。
        """

        self.gid = None
        self.software_id = software_id
        self.software_name = software_name
        self.url = url
        self.filename = filename
        self.save_dir = save_dir
        self.status = "waiting"
        self.total_length = 0
        self.completed_length = 0
        self.download_speed = 0
        self.progress = 0
        self.progress_percent = 0.0
        self.error_message = ""
        self.error_code = ""
        self.engine_diagnostic = ""
        self.retry_count = 0
        self.max_retries = max_retries
        self.options = dict(options or {})
        self.created_at = time.monotonic()
        self.last_progress_at = self.created_at
        self.last_completed_length = 0
        self._speed_sample = 0
        self._speed_sample_time = 0
        self._has_speed_sample = False
        self._differential_speed = 0

    def update_from_status(self, status_data):
        """根据 aria2 tellStatus 返回的字典更新自身状态。

        参数：status_data 是 aria2 RPC 返回的任务状态字典。
        返回值：无。
        副作用：更新当前对象的状态、进度、速度和错误信息。
        注意：暂停和恢复存在短暂延迟，这里会保护本地状态，避免 UI 闪烁。
        """

        previous_completed = self.completed_length
        new_status = status_data.get("status", self.status)
        if (self.status == "paused" and new_status == "active") or \
           (self.status == "active" and new_status == "paused"):
            new_status = self.status
        self.status = new_status
        try:
            self.total_length = int(status_data.get("totalLength", 0))
        except (ValueError, TypeError):
            self.total_length = 0
        try:
            self.completed_length = int(status_data.get("completedLength", 0))
        except (ValueError, TypeError):
            self.completed_length = 0
        try:
            self.download_speed = int(status_data.get("downloadSpeed", 0))
        except (ValueError, TypeError):
            self.download_speed = 0

        # aria2 的瞬时 downloadSpeed 在代理隧道下严重不准，所以保留差分速度。
        now = time.monotonic()
        if self._has_speed_sample:
            elapsed = now - self._speed_sample_time
            if elapsed > 0.5 and self.completed_length > self._speed_sample:
                self._differential_speed = (self.completed_length - self._speed_sample) / elapsed
            elif elapsed > 3.0:
                self._differential_speed = 0
        else:
            self._has_speed_sample = True
        self._speed_sample = self.completed_length
        self._speed_sample_time = now

        if self.total_length > 0:
            self.progress_percent = min(100.0, self.completed_length * 100.0 / self.total_length)
            self.progress = min(100, round(self.progress_percent))
        elif self.completed_length > 0:
            self.progress_percent = 100.0
            self.progress = 100
        else:
            self.progress_percent = 0.0
            self.progress = 0

        error_code = status_data.get("errorCode", "0")
        if error_code and error_code != "0":
            self.error_code = str(error_code)
            raw_message = status_data.get("errorMessage", "未知下载错误")
            self.error_message = f"{raw_message}（aria2 错误码：{self.error_code}）"

        # 只要下载字节数增加，或者 aria2 已经报告出速度，就认为任务有进展。
        if self.completed_length > previous_completed or self.download_speed > 0:
            self.last_progress_at = time.monotonic()
            self.last_completed_length = self.completed_length

    def is_terminal(self):
        """返回任务是否处于终态（complete / error / removed）。"""

        return self.status in ("complete", "error", "removed")

    def is_stalled(self, timeout_seconds=NO_PROGRESS_TIMEOUT_SECONDS):
        """兼容旧调用方的停滞查询接口。

        下载任务的超时和重试由 aria2 统一负责，WinBox 不根据轮询间隔主动删除任务；
        因此该接口始终返回 False，避免多个并发下载被界面层误判为网络失败。
        """
        return False
