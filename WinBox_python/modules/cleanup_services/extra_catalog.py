"""额外审核规则；只清缓存，不把工具数据根目录当作垃圾。"""

def extra_specs(spec):
    """创建明确边界的缓存分类及 Windows 管理项。"""
    return (
        spec("winbox_packages", "WinBox 下载的安装包", "", (),
             "自动读取 WinBox 下载目录，清理根目录及一层软件目录中的安装包和压缩包；保留断点、暂停任务、其他文件和目录结构，不深入解压后的子目录。删除后需重新下载，默认不选。", 0, (), False),
        spec("custom_paths", "自定义清理路径", "", (),
             "通过自定义路径按钮添加并勾选文件夹；清理其中及子目录的文件，保留目录；不限文件类型和时间。", 0, (), False),
        spec("rdp_cache", "Windows 远程桌面缓存", "", (),
             "仅清理远程桌面位图缓存；保留连接设置和凭据，远程桌面运行时跳过。", 0, ("mstsc.exe",), True),
        spec("internet_temp", "临时 Internet 文件", "", (),
             "通过 Windows 接口扫描并清理临时 Internet 文件；不手动删除缓存数据库。", 0, (), True, "system"),
        spec("downloaded_programs", "已下载的程序文件", "", (),
             "由 Windows 清理旧式组件下载缓存，不涉及个人下载文件夹。", 0, (), True, "system"),
        spec("delivery_cache", "Windows 传递优化文件", "", (),
             "通过 Windows 接口清理传递优化缓存；需管理员权限，不停止更新服务。", 0, (), True, "system"),
        spec("windows_thumbnails", "Windows 缩略图缓存", "", (),
             "仅清理当前用户的 thumbcache_*.db；占用中的文件跳过，不关闭资源管理器。缩略图会在查看文件夹时重新生成。", 0, (), True),
        spec("sp_download_cache", "sp下载缓存", "", (),
             "清理 C:/software/simproxy/temp 及子目录内的下载缓存文件，不限文件类型和时间；占用中的文件跳过，保留 temp 目录。", 0),
        spec("pip", "pip 下载缓存", "", (), "仅清 http、http-v2 和 wheels；后续安装可能重新下载，请先结束包安装。", 0, ("pip.exe", "pip3.exe")),
        spec("npm", "npm 下载缓存", "", (), "仅清 _cacache 和 _logs；保留已安装软件和项目依赖。", 0, ("node.exe", "npm.exe")),
        spec("vscode", "VS Code 缓存", "", (), "仅清 Cache、CachedData、CachedExtensionVSIXs；保留设置、扩展、项目和历史。", 0, ("Code.exe",)),
        spec("uv", "uv 未使用缓存", "", (), "通过 uv cache prune 清理标准缓存目录；自定义位置暂不适配。会移除可重建的集中式环境；缓存总量不代表可释放量。", 0, ("uv.exe", "uvx.exe"), False, "uv"),
        spec("recycle", "回收站", "", (), "清空当前用户各磁盘回收站，文件无法再从回收站还原。", 0, (), True, "recycle"),
        spec("system_updates", "系统更新残留", "", (), "由 Windows 判断并清理可移除的更新残留；需管理员权限，不影响正常更新文件。", 0, (), True, "system"),
        spec("defender_cleanup", "Microsoft Defender \u6e05\u7406", "", (), "\u7531 Windows \u6e05\u7406 Defender \u53ef\u79fb\u9664\u6587\u4ef6\uff1b\u9700\u7ba1\u7406\u5458\u6743\u9650\u3002", 0, (), True, "system"),
        spec("old_drivers", "旧驱动包", "", (), "由 Windows 判断可删的设备驱动包；需管理员权限，可能失去旧版驱动回退能力，默认不选。", 0, (), False, "system"),
    )

def extra_rules(rule):
    """白名单使用用户环境变量或用户明确指定的固定路径。"""
    return {
        "winbox_packages": (),
        "custom_paths": (),
        "rdp_cache": (rule("%LocalAppData%/Microsoft/Terminal Server Client/Cache",
                           ("Cache*.bin", "bcache*.bmc"), False),),
        "internet_temp": (), "downloaded_programs": (), "delivery_cache": (),
        "windows_thumbnails": (rule("%LocalAppData%/Microsoft/Windows/Explorer", ("thumbcache_*.db",), False),),
        "sp_download_cache": (rule("C:/software/simproxy/temp", ("*",), True),),
        "pip": tuple(rule("%LocalAppData%/pip/"+name, ("*",), True) for name in ("http", "http-v2", "wheels")),
        "npm": tuple(rule("%LocalAppData%/npm-cache/"+name, ("*",), True) for name in ("_cacache", "_logs")),
        "vscode": tuple(rule("%AppData%/Code/"+name, ("*",), True) for name in ("Cache", "CachedData", "CachedExtensionVSIXs")),
        "uv": (), "recycle": (), "system_updates": (), "defender_cleanup": (), "old_drivers": (),
    }
