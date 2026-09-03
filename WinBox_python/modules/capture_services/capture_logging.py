"""抓包失败日志的字段标准化。"""

import logging


LOGGER = logging.getLogger("winbox.capture")


def log_capture_failure(action, resource, reason, suggestion="", task_type=""):
    """记录抓包失败定位信息，不记录密码、候选字典或数据包正文。

    参数：action 是失败动作；resource 是设备/文件/脚本；reason 是详细原因；suggestion 是
    建议处理方式；task_type 是任务类型。返回值无，副作用仅写入现有 Python 日志处理器。
    """

    LOGGER.error(
        "capture failure task=%s action=%s resource=%s reason=%s suggestion=%s",
        task_type,
        action,
        resource,
        reason,
        suggestion,
    )
