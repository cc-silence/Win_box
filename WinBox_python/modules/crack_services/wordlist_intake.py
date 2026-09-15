"""字典工具目录导入：复用文本来源枚举，在受监督子进程中读取网络目录。"""

from dataclasses import dataclass
from .dictionary_sources import resolve_dictionary_sources


@dataclass(frozen=True)
class IntakeRequest:
    """只冻结目标列表与拖入路径，不读配置或写来源。"""
    inputs: tuple
    key: str
    operation: str = "intake"
    performance: str = "balanced"
    timeout_seconds: int = 120


def collect_wordlist_paths(request, cancel, progress):
    """递归扫描已有文本格式，取消不提交部分列表，错误留给终局汇总。"""
    notes = []
    progress(dict(phase="扫描文件夹", current=0, total=0, detail="正在递归查找文本字典，可取消。"))
    paths = resolve_dictionary_sources(request.inputs, cancel, allow_empty=True,
                                       unavailable=lambda exc: notes.append(str(exc)))
    if len(paths) > 10000:
        raise ValueError("一次最多导入 10000 个字典文件，请分批选择更小的文件夹。")
    return dict(files=paths, notes=notes)
