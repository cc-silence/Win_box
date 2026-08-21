"""aria2 低磁盘负载兼容模式的公共规则。"""

# 兼容模式优先保证系统可用性。3 MB/s 对机械硬盘、虚拟磁盘和宿主机共享存储的持续写入
# 压力较低；用户关闭模式后继续使用其自定义的总下载限速。
LOW_DISK_IO_LIMIT_MBPS = 3.0


def low_disk_io_mode_enabled(config):
    """判断下载配置是否启用低磁盘负载兼容模式。

    参数：config 是 DownloadConfigManager.load() 返回的 ConfigParser。
    返回值：True 表示 aria2 必须使用逐步增长、单连接、单分片和低速策略。
    副作用：无，不修改配置文件。
    调用限制：配置缺少该字段时返回 False，保证旧配置保持原有下载性能。
    """
    return str(
        config.get("aria2", "gradual_file_allocation", fallback="false")
    ).strip().lower() in {"1", "true", "yes", "on"}


def effective_total_download_limit_mbps(config):
    """计算当前配置实际应使用的总下载限速。

    参数：config 是 DownloadConfigManager.load() 返回的 ConfigParser。
    返回值：非兼容模式返回用户设置的非负 MB/s 数值；兼容模式将有效速度封顶为 3 MB/s，
    但用户填写的 0 到 3 MB/s 数值会原样生效。0 在普通模式表示不限速，在兼容模式表示
    使用兼容模式的 3 MB/s 上限。
    副作用：无，不修改配置文件或界面输入值，关闭兼容模式后原总限速可继续使用。
    """
    try:
        configured_limit = max(
            0.0,
            config.getfloat("aria2", "max_overall_download_limit_mbps", fallback=0.0),
        )
    except ValueError:
        configured_limit = 0.0

    if not low_disk_io_mode_enabled(config):
        return configured_limit
    if configured_limit <= 0:
        return LOW_DISK_IO_LIMIT_MBPS
    return min(configured_limit, LOW_DISK_IO_LIMIT_MBPS)
