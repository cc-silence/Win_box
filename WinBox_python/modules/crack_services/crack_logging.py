"""跑包失败日志；密码明文与候选字典内容永不进日志。"""

from datetime import datetime, timezone
from pathlib import Path


def append_crack_error(log_dir, action, target, reason, suggestion=""):
    """追加一条跑包失败记录并返回日志路径。

    参数 action 是导入/探测/跑包等动作名；target 是目标文件名（仅 basename，
    防绝对路径泄露用户目录结构）；reason/suggestion 是原因与建议。只写文件，
    不抛异常；调用方在后台线程使用。
    """

    try:
        directory = Path(str(log_dir or ""))
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "crack-error.log"
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        lines = [f"[{stamp}] {action} | {Path(str(target or '')).name} | {reason}"]
        if suggestion:
            lines.append(f"建议：{suggestion}")
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        return str(path)
    except OSError:
        return ""
