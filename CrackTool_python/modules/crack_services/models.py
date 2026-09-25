"""跑包服务层稳定数据模型。"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Tuple
from uuid import uuid4


@dataclass(frozen=True)
class TargetGroup:
    """一级目标组；身份与名称、展开状态独立。"""

    group_id: str
    name: str
    expanded: bool = True


class CrackTaskState(str, Enum):
    """跑包任务状态；页面只依赖这些稳定状态，不读取进程对象。"""

    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    FAILED = "failed"


@dataclass(frozen=True)
class CrackTarget:
    """一个待跑握手文件：hash_file 是归一化后的 hashcat 输入（22000/hccapx），
    source 是用户原始文件，mode 是 22000/2500，ssid 用于展示，ssid_hex 保留网络身份原始字节，status 为
    pending/running/cracked/failed/exhausted，password 永不进本模型。"""

    hash_file: str = ""
    source: str = ""
    mode: str = "22000"
    ssid: str = ""
    bssid: str = ""
    status: str = "pending"
    note: str = ""
    result_file: str = ""
    selected: bool = False

    progress: "CrackProgress" = field(default_factory=lambda: CrackProgress())
    elapsed_seconds: float = 0.0
    attempt: int = 0
    found_dictionary: str = ""
    processed: bool = False
    target_id: str = field(default_factory=lambda: uuid4().hex)
    group_id: str = ""
    ssid_hex: str = ""
    completed_preset_ids: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CrackDevice:
    """hashcat 计算设备：kind 取 cpu/gpu/unknown，backend 如 CUDA/HIP/OpenCL，
    selected 表示本次任务是否选用。"""

    device_id: str = ""
    name: str = ""
    kind: str = "unknown"
    backend: str = ""
    selected: bool = False

    memory_mb: float = 0.0
    pci_address: str = ""
    vendor: str = ""


@dataclass(frozen=True)
class CrackProgress:
    """跑包进度：indeterminate 时只显示状态条；detail 进 tooltip。"""

    title: str = ""
    current: int = 0
    total: int = 0
    detail: str = ""
    indeterminate: bool = True
    speed: str = ""
    guess: str = ""
    job_text: str = ""
    job_index: int = 0
    job_total: int = 0
    eta: str = ""
    hw: str = ""
    average_speed: float = 0.0
    phase_id: str = ""
    counter_unit: str = "hashes"
    speed_unit: str = "H/s"
    temperature: str = ""
    utilization: str = ""
    fan: str = ""
    core_clock: str = ""
    memory_clock: str = ""
    workers: str = ""
    memory_capacity: str = ""


@dataclass(frozen=True)
class CrackSnapshot:
    """常驻服务快照，页面重建后回放；不含密码明文。"""

    task_state: str = CrackTaskState.IDLE.value
    targets: Tuple[CrackTarget, ...] = ()
    current_index: int = -1
    progress: CrackProgress = field(default_factory=CrackProgress)
    devices: Tuple[CrackDevice, ...] = ()
    hashcat_version: str = ""
    last_error: str = ""
    found_count: int = 0
    last_cracked_file: str = ""
    started_at: float = 0.0
    groups: Tuple[TargetGroup, ...] = ()
    root_order: Tuple[str, ...] = ()
    gpu_requested_cuda: bool = False
    rest_status: str = ""
    rest_can_hold: bool = False
    batch_target_ids: Tuple[str, ...] = ()


__all__ = [
    "TargetGroup",
    "CrackTaskState",
    "CrackTarget",
    "CrackDevice",
    "CrackProgress",
    "CrackSnapshot",
]
