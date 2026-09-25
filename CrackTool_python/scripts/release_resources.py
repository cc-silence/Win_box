"""发布资源的纯路径策略；不加载应用或修改源文件。"""


def is_hashcat_runtime_cache(path):
    """判断发布相对路径是否为 Hashcat 运行缓存，兼容 TOC 和 ZIP 前缀。"""
    parts = tuple(part.casefold() for part in str(path).replace("\\", "/").split("/") if part)
    for index in range(len(parts) - 2):
        if parts[index:index + 2] == ("bin", "hashcat"):
            tail = parts[index + 2:]
            return tail == ("hashcat.dictstat2",) or tail[0] == "kernels"
    return False


# Exact runtime paths, not filename wildcards: keep rendering and native input.
UNUSED_QT_PATHS = frozenset({
    "qt6virtualkeyboard.dll", "qt6quick.dll", "qt6qml.dll", "qt6qmlmodels.dll",
    "plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll",
})
UNUSED_QT_DLLS = frozenset(path.rsplit("/", 1)[-1] for path in UNUSED_QT_PATHS)


def is_excluded_release_resource(path):
    """Shared collection/inventory policy for this Windows Widgets application."""
    normalized = str(path).replace("\\", "/").casefold()
    parts = tuple(part for part in normalized.split("/") if part)
    if is_hashcat_runtime_cache(path):
        return True
    if parts[-3:] == ("bin", "hashcat", "hashcat.bin"):
        return True
    if "pyside6" in parts:
        relative = "/".join(parts[parts.index("pyside6") + 1:])
        return relative in UNUSED_QT_PATHS
    return False


def verify_release_resources(paths):
    """Fail the build if an excluded resource reappears in a folder or ZIP."""
    for path in paths:
        if is_excluded_release_resource(path):
            raise RuntimeError("Excluded release resource: " + str(path))


def verify_qt_dependencies(package):
    """Check normal and delayed PE imports before publishing a trimmed Qt tree."""
    import pefile
    qt = package / "resources" / "PySide6"
    for relative in ("opengl32sw.dll", "Qt6OpenGL.dll", "Qt6Core.dll", "Qt6Gui.dll",
                     "Qt6Widgets.dll", "Qt6Network.dll", "Qt6Svg.dll",
                     "plugins/platforms/qwindows.dll", "plugins/iconengines/qsvgicon.dll"):
        if not (qt / relative).is_file():
            raise RuntimeError("Required Qt resource missing: " + relative)
    checked = 0
    for path in qt.rglob("*"):
        if not path.is_file() or path.suffix.casefold() not in (".dll", ".pyd"):
            continue
        with pefile.PE(str(path), fast_load=True) as binary:
            binary.parse_data_directories(directories=[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
            ])
            imports = (getattr(binary, "DIRECTORY_ENTRY_IMPORT", [])
                       + getattr(binary, "DIRECTORY_ENTRY_DELAY_IMPORT", []))
            for entry in imports:
                name = entry.dll.decode("ascii").casefold()
                if name in UNUSED_QT_DLLS:
                    raise RuntimeError(f"Retained Qt file {path.name} needs excluded {name}")
        checked += 1
    return checked


def filter_resource_toc(entries):
    """返回不含运行缓存的 PyInstaller TOC，不触碰来源内容。"""
    return [entry for entry in entries if not is_excluded_release_resource(entry[0])]
