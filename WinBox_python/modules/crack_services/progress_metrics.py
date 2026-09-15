"""进度显示的单位与时长规范化，不依赖页面或时钟。"""

import math
import re


def parse_speed(text):
    """只读取吞吐数值和单位，丢弃内核耗时及调优参数。"""
    match = re.match(r"\s*(\d+(?:\.\d+)?)\s*([kMGT]?)(H/s|candidates/s)\b", str(text))
    if not match:
        return None
    value = float(match[1]) * 1000 ** (" kMGT".index(match[2]) if match[2] else 0)
    return (value, match[3]) if math.isfinite(value) else None


def format_speed(value, unit="H/s"):
    """以固定一位小数和明确单位显示速度。"""
    for prefix in ("", "k", "M", "G", "T"):
        if value < 1000 or prefix == "T":
            return f"{value:.1f} {prefix}{unit}"
        value /= 1000


def format_duration(seconds):
    """剩余时长统一为日和固定时分秒，不显示引擎日期正文。"""
    total = max(0, int(seconds))
    days, total = divmod(total, 86400)
    hours, total = divmod(total, 3600)
    minutes, seconds = divmod(total, 60)
    return (f"{days}天 " if days else "") + f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_duration_hms(seconds):
    """显示完整时分秒；舍去不足一秒部分，小时累计且不按天回绕。"""
    hours, rest = divmod(max(0, int(seconds or 0)), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours} 时 {minutes} 分 {secs} 秒"


def format_eta_hms(text):
    """仅转换已知 ETA 的时钟格式，保留约数标记和未知原因，不重新估算。"""
    def convert(match):
        days, hours, minutes, seconds = match.groups()
        return format_duration_hms(int(days or 0) * 86400 + int(hours) * 3600
                                   + int(minutes) * 60 + int(seconds))
    return re.sub(r"(?<![\d:])(?:(\d+)天\s*)?(\d+):([0-5]\d):([0-5]\d)(?![\d:])",
                  convert, str(text or ""))


def password_speed(value):
    """仅在展示边界转换单位，后端数值及解析协议保持原样。"""
    return f"每秒 {max(0, value):,.1f}".removesuffix(".0") + " 个密码"


def benchmark_summary(text):
    """从原始基准提取吞吐，调优参数留在诊断正文。"""
    speeds = []
    for line in str(text).splitlines():
        if not re.match(r"Speed\.#(?:\d+|\*)", line):
            continue
        match = re.search(r"(\d+(?:\.\d+)?\s*[kMGT]?(?:H/s|candidates/s))\b", line)
        if match and (parsed := parse_speed(match[1])):
            speeds.append(password_speed(parsed[0]))
    return "；".join(speeds[:8])


def normalize_eta(text):
    """提取 Hashcat 括号内相对时长；未知日期不能伪造为剩余秒数。"""
    text = str(text)
    relative = re.search(r"\(([^()]*)\)\s*$", text)
    value = relative[1] if relative else text
    parts = re.findall(r"(\d+)\s*(days?|hours?|mins?|minutes?|secs?|seconds?)\b", value, re.I)
    if not parts:
        return ""
    return format_duration(sum(int(number) * (86400 if unit.lower().startswith("day") else
        3600 if unit.lower().startswith("hour") else 60 if unit.lower().startswith("min") else 1)
        for number, unit in parts))
