"""发布资源的纯路径策略；不加载应用或修改源文件。"""


def is_hashcat_runtime_cache(path):
    """判断发布相对路径是否为 Hashcat 运行缓存，兼容 TOC 和 ZIP 前缀。"""
    parts = tuple(part.casefold() for part in str(path).replace("\\", "/").split("/") if part)
    for index in range(len(parts) - 2):
        if parts[index:index + 2] == ("bin", "hashcat"):
            tail = parts[index + 2:]
            return tail == ("hashcat.dictstat2",) or tail[0] == "kernels"
    return False


def filter_resource_toc(entries):
    """返回不含运行缓存的 PyInstaller TOC，不触碰来源内容。"""
    return [entry for entry in entries
            if not is_hashcat_runtime_cache(entry[0]) and not is_removed_crack_resource(entry[0])]


def is_removed_crack_resource(path):
    """独立跑包工具的资源不再进入 WinBox 发布包。"""
    parts = tuple(part.casefold() for part in str(path).replace("\\", "/").split("/") if part)
    return any(parts[index:index + 2] == ("bin", "hashcat") for index in range(len(parts) - 1)) or (
        len(parts) >= 3 and parts[-3:-1] == ("config", "capture") and parts[-1].startswith("crack_"))
