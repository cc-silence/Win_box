"""更新脚本临时工作目录服务。

主要作用：为每次更新在用户可写目录创建独立工作区，避免自定义脚本向
WinBox 安装目录写入临时下载包、解压文件或生成资源。
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from pathlib import Path


FAILED_WORKSPACE_RETENTION_DAYS = 7


def cleanup_stale_update_workspaces(base_dir: Path) -> None:
    """清理超过保留期的失败更新工作目录。

    参数 base_dir 是 ``%LOCALAPPDATA%\\WinBox\\update-work`` 根目录。返回值：无。
    副作用：递归删除根目录下一层且最后修改时间超过 7 天的目录；不会读取或删除下载包、
    安装目录、持久更新日志，也不会处理调用方已经配置的当前工作目录。

    失败现场需要暂时保留，便于用户根据 MSI 日志、脚本日志排查；但长期不清理会让大型
    安装器副本持续占用磁盘。只在创建下一次独立工作目录前清理过期目录，避免干扰当前
    任务和并行任务。
    """

    cutoff = time.time() - FAILED_WORKSPACE_RETENTION_DAYS * 24 * 60 * 60
    try:
        candidates = list(base_dir.iterdir())
    except OSError:
        return
    for candidate in candidates:
        try:
            if not candidate.is_dir() or candidate.stat().st_mtime >= cutoff:
                continue
            shutil.rmtree(candidate, ignore_errors=True)
        except OSError:
            # 临时文件被杀毒软件占用或权限异常时，留到下次创建工作区再重试。
            continue


def ensure_update_workspace(config, software_name):
    """确保更新配置含有本次可写工作目录。

    参数 config 是本次更新的内存配置字典，software_name 用于生成可读目录前缀。
    返回值是工作目录 Path，并会把真实路径写入 config["workspace_dir"]。
    副作用：在 LOCALAPPDATA\\WinBox\\update-work 下创建目录；LOCALAPPDATA
    不可用时回退系统临时目录。该字段只存在于运行时配置，不会写回用户 JSON。
    """

    configured = str(config.get("workspace_dir", "") or "").strip()
    if configured:
        workspace = Path(configured)
        workspace.mkdir(parents=True, exist_ok=True)
    else:
        base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WinBox" / "update-work"
        base.mkdir(parents=True, exist_ok=True)
        cleanup_stale_update_workspaces(base)
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(software_name or "update"))[:40] or "update"
        workspace = Path(tempfile.mkdtemp(prefix=f"{safe_name}_", dir=base))
        config["workspace_dir"] = str(workspace)
    return workspace


def cleanup_update_workspace(config):
    """删除本次更新成功后不再需要的工作目录。

    参数 config 是包含 workspace_dir 的运行时配置。返回值无。
    副作用：递归删除该目录；删除失败会被忽略，避免临时清理覆盖实际更新结果。
    失败更新不会调用本函数，以保留现场供用户排查。
    """

    workspace = str(config.get("workspace_dir", "") or "").strip()
    if workspace:
        shutil.rmtree(workspace, ignore_errors=True)
