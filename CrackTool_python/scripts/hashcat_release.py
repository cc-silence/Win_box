"""Hashcat release inventory and executable argument checks; no computation."""
import hashlib
import re
import subprocess
from pathlib import Path
from release_resources import is_hashcat_runtime_cache, is_excluded_release_resource
from modules.desktop_shell.application_identity import PACKAGE_NAME
ROOT_DIR = Path(__file__).resolve().parents[1]
PACKAGE_DIR = ROOT_DIR / "dist" / PACKAGE_NAME
BuildError = RuntimeError
def log(message):
    print(message, flush=True)

def verify_hashcat_arguments(root: Path) -> None:
    """用真实 EXE 解析实际后端参数；帮助宣称支持不等于 Windows 实际接受。"""
    from modules.crack_services.gpu_backend import backend_arguments
    for use_cuda, cpu_only in ((False, False), (True, False), (False, True)):
        result = subprocess.run([str(root / "hashcat.exe"), *backend_arguments(use_cuda, cpu_only=cpu_only), "--help"],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        if result.returncode:
            raise BuildError(f"Hashcat argument validation failed: {root}; CUDA={use_cuda}, CPU={cpu_only}\n"
                             f"{result.stderr or result.stdout}")
    log("Hashcat actual backend arguments accepted: OpenCL, CUDA and CPU policy")

def verify_packaged_hashcat(strict=False) -> None:
    """核验随包 hashcat 资源完整性和版本；只读文件，不执行 GPU 计算。"""

    source = ROOT_DIR / "bin" / "hashcat"
    packaged = PACKAGE_DIR / "bin" / "hashcat"
    verify_no_hashcat_cache(path.relative_to(PACKAGE_DIR) for path in PACKAGE_DIR.rglob("*"))
    checked = 0
    expected = set()
    for path in source.rglob("*"):
        if not path.is_file() or is_excluded_release_resource(path.relative_to(ROOT_DIR)):
            continue
        target = packaged / path.relative_to(source)
        expected.add(path.relative_to(source))
        if not target.is_file() or path.stat().st_size != target.stat().st_size:
            raise BuildError(f"Hashcat package resource missing or changed: {target}")
        if strict and hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(target.read_bytes()).digest():
            raise BuildError(f"Hashcat package resource missing or changed: {target}")
        checked += 1
    if expected != {path.relative_to(packaged) for path in packaged.rglob("*") if path.is_file()}:
        raise BuildError("Hashcat package inventory differs from source.")
    for root in (source, packaged):
        try:
            result = subprocess.run(
                [str(root / "hashcat.exe"), "--version"], cwd=root,
                capture_output=True, text=True, encoding="utf-8", timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BuildError(f"Cannot verify hashcat version: {root}: {exc}") from exc
        if result.returncode or not re.fullmatch(r"v\d+\.\d+\.\d+\S*", result.stdout.strip()):
            raise BuildError(f"Invalid hashcat version: {root}: {result.stdout} {result.stderr}")
        if root == source:
            version = result.stdout.strip()
        elif result.stdout.strip() != version:
            raise BuildError("Packaged hashcat version differs from source.")
    verify_hashcat_arguments(packaged)
    log(f"hashcat {version}: {checked} resource files verified ({'SHA256' if strict else 'inventory/size'})")

def verify_no_hashcat_cache(paths) -> None:
    """拒绝发布目录或 ZIP 内的运行缓存，路径由调用方提供。"""
    for path in paths:
        if is_hashcat_runtime_cache(path):
            raise BuildError(f"Forbidden Hashcat runtime cache: {path}")
