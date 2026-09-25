# -*- mode: python ; coding: utf-8 -*-
"""独立跑包工具发布入口，只收集本工程及必需运行资源。"""
from pathlib import Path
import sys
ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT / "scripts"))
from release_resources import filter_resource_toc

a = Analysis(
    ["main.py"], pathex=[str(ROOT)],
    binaries=[], datas=[("themes", "themes"), ("images/icons", "images/icons"),
                       ("bin", "bin"), ("icon.ico", "."),
                       ("images/security-protection-protect-key-password-login_108554.svg", "images")],
    hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "pytest", "paramiko",
              "modules.capture_services.capture_service",
              "modules.main_pages.software_download_page", "modules.main_pages.software_update_page"],
    noarchive=False, optimize=0,
)
a.datas = filter_resource_toc(a.datas)
a.binaries = filter_resource_toc(a.binaries)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="CrackTool",
          debug=False, bootloader_ignore_signals=False, strip=False, upx=True,
          console=False, icon="icon.ico", contents_directory="resources")
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, name="CrackTool")
