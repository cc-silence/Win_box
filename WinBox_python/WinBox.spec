# -*- mode: python ; coding: utf-8 -*-

"""WinBox PyInstaller 打包配置。

本配置生成两个可执行文件：
- WinBox.exe：主 GUI 程序，windowed 模式，不显示控制台。
- WinBoxScriptHost.exe：Python 用户脚本宿主，console 模式，负责在无 Python
  环境下执行 user_scripts 里的 .py 脚本并输出 JSON。

资源目录先由 PyInstaller 放入 _internal，打包完成后由命令移动到 exe 同级，
方便用户编辑 config、images、themes、bin、user_scripts。
"""


import ast
import re
import sys

from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

# 版本号唯一真相源是 main.py 顶部的 APP_VERSION 常量。
# spec 加载时用 ast 直接读源码（不 import，避免拉起 PySide6/Qt），
# 用 PyInstaller 自带的 VSVersionInfo 构建对象，直接交给 EXE(version=...)。
# SPECPATH 是 PyInstaller 提供的 spec 所在目录（spec 命名空间无 __file__），
# 据此定位 main.py，与调用时的 cwd 无关。
SPEC_DIR = Path(SPECPATH)
sys.path.insert(0, str(SPEC_DIR))
from scripts.release_resources import filter_resource_toc
_tree = ast.parse((SPEC_DIR / "main.py").read_text(encoding="utf-8"))
APP_VERSION = next(
    node.value.value
    for node in _tree.body
    if isinstance(node, ast.Assign)
    and getattr(node.targets[0], "id", "") == "APP_VERSION"
)

_match = re.fullmatch(r"(\d+(?:\.\d+){0,3})(?:[_+-][A-Za-z0-9._+-]+)?", APP_VERSION)
if _match is None:
    raise ValueError(f"Invalid APP_VERSION: {APP_VERSION}")
_parts = _match.group(1).split(".")
while len(_parts) < 4:
    _parts.append("0")
_file_version = ".".join(_parts)
VERSION_INFO = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=tuple(int(p) for p in _parts[:4]),
        prodvers=tuple(int(p) for p in _parts[:4]),
        mask=0x3F,
        flags=0x0,
        OS=0x40004,
        fileType=0x1,
        subtype=0x0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "080404b0",
                    [
                        StringStruct("CompanyName", "WinBox"),
                        StringStruct("FileDescription", "WinBox Toolbox"),
                        StringStruct("FileVersion", _file_version),
                        StringStruct("InternalName", "WinBox"),
                        StringStruct("OriginalFilename", "WinBox.exe"),
                        StringStruct("ProductName", "WinBox"),
                        StringStruct("ProductVersion", APP_VERSION),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

datas = [
    ('images', 'images'),
    ('config', 'config'),
    ('themes', 'themes'),
    ('bin', 'bin'),
    ('user_scripts', 'user_scripts'),
    ('icon.ico', '.'),
]

excludes = [
    'tkinter',
    'matplotlib',
    'numpy',
    'pandas',
    'pytest',
    'PySide6.QtWebEngineWidgets',
    'PySide6.QtWebEngineCore',
    'PySide6.QtWebEngineQuick',
    'PySide6.QtWebChannel',
]

# 用户脚本在运行时通过 runpy 执行，PyInstaller 无法静态分析这些脚本。
# 这里在 spec 加载时用 AST 扫描 user_scripts 的全部 Python 脚本，收集顶层导入，
# 排除脚本自身同级模块，保证无 Python 环境也能执行（与构建校验使用同一规则）。
_spec_script_root = SPEC_DIR / "user_scripts"
_spec_local_modules = {
    script.stem for script in _spec_script_root.rglob("*.py")
} if _spec_script_root.is_dir() else set()
_spec_collected_imports = {"requests"}
if _spec_script_root.is_dir():
    for _script in _spec_script_root.rglob("*.py"):
        _script_tree = ast.parse(_script.read_text(encoding="utf-8"), filename=str(_script))
        for _node in ast.walk(_script_tree):
            if isinstance(_node, ast.Import):
                _spec_collected_imports.update(
                    _alias.name for _alias in _node.names
                    if _alias.name.split(".", 1)[0] not in _spec_local_modules
                )
            elif isinstance(_node, ast.ImportFrom) and _node.level == 0 and _node.module:
                if _node.module.split(".", 1)[0] not in _spec_local_modules:
                    _spec_collected_imports.add(_node.module)
script_host_hiddenimports = sorted(
    module for module in _spec_collected_imports if module != "__future__"
)


gui_a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[(str(SPEC_DIR / 'bin/router_terminal/winbox_terminal.dll'), 'bin/router_terminal')],
    datas=datas,
    hiddenimports=[
        'py7zr',
        'paramiko',
        'cryptography',
        'bcrypt',
        'nacl',
        'invoke',
        'cffi',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
gui_a.datas = [entry for entry in filter_resource_toc(gui_a.datas)
               if entry[0].replace('\\', '/') != 'bin/router_terminal/winbox_terminal.dll']
gui_a.binaries = filter_resource_toc(gui_a.binaries)
gui_pyz = PYZ(gui_a.pure)
gui_exe = EXE(
    gui_pyz,
    gui_a.scripts,
    [],
    exclude_binaries=True,
    name='WinBox',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    version=VERSION_INFO,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='icon.ico',
    contents_directory='resources',
)

host_a = Analysis(
    ['scripts/script_host_main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=script_host_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
host_a.datas = filter_resource_toc(host_a.datas)
host_a.binaries = filter_resource_toc(host_a.binaries)
host_pyz = PYZ(host_a.pure)
host_exe = EXE(
    host_pyz,
    host_a.scripts,
    [],
    exclude_binaries=True,
    name='WinBoxScriptHost',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    version=VERSION_INFO,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='icon.ico',
    contents_directory='.',
)

updater_a = Analysis(
    ['scripts/app_update_helper.py'], pathex=[str(SPEC_DIR)], binaries=[],
    datas=[],
    hiddenimports=[], excludes=excludes + ['PySide6', 'shiboken6'], noarchive=False,
)
updater_pyz = PYZ(updater_a.pure)
updater_exe = EXE(
    updater_pyz, updater_a.scripts, updater_a.binaries, updater_a.datas,
    name='WinBoxUpdateWorker', console=False, upx=True, icon='icon.ico', version=VERSION_INFO,
)

coll = COLLECT(
    gui_exe,
    host_exe,
    updater_exe,
    gui_a.binaries,
    gui_a.datas,
    host_a.binaries,
    host_a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='WinBox',
)
