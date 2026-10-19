"""Winapp2 的审核白名单；规则原文与 CC BY-SA 许可保存在 bin/cleanup。"""
from dataclasses import dataclass
import configparser
import hashlib
from pathlib import Path

RULES_SHA256 = "c109621ff8c4b02211462e0137fc7b14fa03b07edc8c7b7814b5722cb9b2bba7"

@dataclass(frozen=True)
class CleanerSpec:
    """用户可见分类；文件规则走审核白名单，专用系统项目由独立适配器处理。"""
    key: str
    title: str
    section: str
    fields: tuple
    hint: str
    age_days: int = 0
    processes: tuple = ()
    recommended: bool = True
    kind: str = "files"
    warning: str = ""

SPECS = (
    CleanerSpec("user_temp", "用户临时文件", "Windows Temporary Files *", (3, 4),
                "保留最近 7 天的临时文件，跳过 WinBox 和清理任务自身文件。", 7),
    CleanerSpec("system_temp", "系统临时文件", "Windows Temporary Files *", (8, 10),
                "保留最近 7 天的文件；需要管理员权限的项目会跳过并说明。", 7),
    CleanerSpec("reports", "旧错误报告", "Windows Error Reporting *", (3, 4),
                "清理已归档的错误报告，保留最近 7 天的报告。", 7),
    CleanerSpec("dumps", "崩溃转储文件", "Windows Error Reporting *", (1, 6),
                "删除后无法用这些转储排查旧崩溃；保留最近 7 天的文件。", 7, (), False),
    CleanerSpec("chrome", "Chrome 缓存", "Google Chrome Caches *", (4, 18),
                "仅清理缓存；运行 Chrome 时跳过，不清密码、Cookie 和浏览历史。",
                0, ("chrome.exe",)),
    CleanerSpec("edge", "Edge 缓存", "Microsoft Edge Caches *", (4, 21),
                "仅清理缓存；运行 Edge 时跳过，不清密码、Cookie 和浏览历史。",
                0, ("msedge.exe",)),
    CleanerSpec("firefox", "Firefox 缓存", "Mozilla Firefox Caches *", (5, 7, 9),
                "清理标准及已识别便携版的缓存、启动缓存和缩略图；Firefox 运行时跳过，保留书签、密码和登录数据。",
                0, ("firefox.exe",)),
    CleanerSpec("brave", "Brave 缓存", "Brave Caches *", (4, 17),
                "仅清理缓存，运行 Brave 时跳过。", 0, ("brave.exe",)),
    CleanerSpec("vivaldi", "Vivaldi 缓存", "Vivaldi Caches *", (4,),
                "仅清理缓存，运行 Vivaldi 时跳过。", 0, ("vivaldi.exe",)),
    CleanerSpec("opera", "Opera 缓存", "Opera Caches *", (4, 18, 21, 22),
                "仅清理缓存，运行 Opera 时跳过。", 0, ("opera.exe",)),
    CleanerSpec("directx", "DirectX 着色器缓存", "Microsoft DirectX Shader Cache *", (1, 2),
                "可重建的图形缓存；清理后游戏首次启动可能重新编译。", 0, (), False),
    CleanerSpec("nvidia", "NVIDIA 着色器缓存", "NVIDIA Shader Cache *", (1, 2, 3, 7, 8, 9),
                "可重建的图形缓存；请先关闭游戏，清理后可能重新编译。", 0, (), False),
    CleanerSpec("intel", "Intel 着色器缓存", "Intel Shader Cache *", (1, 2, 3),
                "可重建的图形缓存；请先关闭游戏。", 0, (), False),
)

from .extra_catalog import extra_specs, extra_rules
SPECS += extra_specs(CleanerSpec)
from .chat_catalog import chat_specs, chat_rules
SPECS += chat_specs(CleanerSpec)

@dataclass(frozen=True)
class FileRule:
    """审核后的文件匹配规则；REMOVESELF 只递归清文件，保留目录结构。"""
    path: str
    patterns: tuple
    recursive: bool

def load_rules(resource_root):
    """验证上游文件完整性并提取白名单，不把任意新规则自动加入清理范围。"""
    data = (Path(resource_root) / "Winapp2.ini").read_bytes()
    if hashlib.sha256(data).hexdigest() != RULES_SHA256:
        raise ValueError("清理规则文件已变化或损坏，请恢复 WinBox 自带的规则文件。")
    parser = configparser.RawConfigParser(interpolation=None, strict=True)
    parser.read_string(data.decode("utf-8-sig"))
    result = {}
    extras = extra_rules(FileRule)
    extras.update(chat_rules(FileRule))
    for spec in SPECS:
        if not spec.section:
            result[spec.key] = extras[spec.key]
            continue
        rules = []
        for field in spec.fields:
            value = parser.get(spec.section, "FileKey" + str(field))
            parts = value.split("|")
            if len(parts) not in (2, 3) or (len(parts) == 3 and parts[2] not in ("RECURSE", "REMOVESELF")):
                raise ValueError("清理规则格式不受支持：" + spec.title)
            patterns = tuple(parts[1].split(";"))
            if not parts[0] or not all(patterns) or any("/" in p or "\\" in p for p in patterns):
                raise ValueError("清理规则的匹配范围无效：" + spec.title)
            rules.append(FileRule(parts[0], patterns, len(parts) == 3))
        result[spec.key] = tuple(rules)
    return result
