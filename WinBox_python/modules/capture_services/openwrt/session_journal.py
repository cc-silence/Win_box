"""OpenWrt 抓包恢复现场的会话记录模型。"""

from dataclasses import asdict, dataclass, field


@dataclass
class SessionJournal:
    """记录本任务创建的远端资源，供异常重连后精确恢复。"""

    session_id: str
    task_type: str
    remote_work_dir: str
    remote_pids: list[int] = field(default_factory=list)
    monitor_section: str = ""
    backup_path: str = ""
    cleanup_stage: str = "not_started"

    def to_dict(self):
        """返回可序列化副本，不包含密码或候选字典内容。"""

        return asdict(self)
