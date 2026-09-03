"""从 OpenWrt 官方仓库准备可离线安装的软件包套装。"""

import argparse
import gzip
import json
import shutil
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from scripts.openwrt_packages.dependency_resolver import resolve_dependency_closure
from scripts.openwrt_packages.package_index import parse_packages_index
from scripts.openwrt_packages.package_verifier import verify_package_file


OFFICIAL_BASE = "https://downloads.openwrt.org/releases"
ROOT_PACKAGES = ("aircrack-ng", "hcxdumptool", "reaver", "openssh-sftp-server")


def index_sources(profile):
    """返回目标专用和架构 feed 索引 URL。"""

    release = profile["release"]
    target, subtarget = profile["target"].split("/", 1)
    arch = profile["package_architecture"]
    sources = [
        ("target", f"{OFFICIAL_BASE}/{release}/targets/{target}/{subtarget}/packages"),
    ]
    sources.extend(
        (feed, f"{OFFICIAL_BASE}/{release}/packages/{arch}/{feed}")
        for feed in ("base", "packages", "routing")
    )
    return tuple(sources)


def fetch_profile(profile, output_root):
    """下载索引、计算闭包、校验 IPK 并生成 manifest。

    profile 必须包含 release、target、package_architecture，来自真实设备探测或受控支持矩阵。
    副作用：联网访问 OpenWrt 官方 HTTPS，向 output_root 写经过校验的软件包。
    """

    output_root = Path(output_root).resolve()
    if profile.get("package_system", "opkg") != "opkg":
        raise ValueError("离线 IPK 下载器只支持 opkg。")
    target_parts = str(profile.get("target", "")).split("/")
    segments = (profile.get("release", ""), *target_parts, profile.get("package_architecture", ""))
    if len(target_parts) != 2 or not all(_safe_segment(value) for value in segments):
        raise ValueError("OpenWrt profile 包含不安全或不完整的路径字段。")
    profile_dir = output_root / profile["release"] / Path(*profile["target"].split("/")) / profile["package_architecture"]
    if output_root not in profile_dir.resolve().parents:
        raise ValueError("OpenWrt profile 目录超出离线包根目录。")
    ipk_dir = profile_dir / "ipk"
    index_dir = profile_dir / "indexes"
    ipk_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    records = []
    indexes = []
    for feed, base_url in index_sources(profile):
        url = base_url + "/Packages.gz"
        raw = _download_bytes(url)
        index_path = index_dir / f"{feed}-Packages.gz"
        index_path.write_bytes(raw)
        text = gzip.decompress(raw).decode("utf-8")
        records.extend(parse_packages_index(text, feed, base_url))
        indexes.append({"feed": feed, "url": url, "size": len(raw)})
    resolved, unresolved = resolve_dependency_closure(records, ROOT_PACKAGES)
    unresolved_external = [item for item in unresolved if item.get("reason") != "device-provided"]
    if unresolved_external:
        names = "、".join(item["name"] for item in unresolved_external)
        raise RuntimeError(f"OpenWrt 离线依赖闭包不完整，索引中缺少：{names}")
    resolved_names = {record.name for record in resolved}
    missing_roots = [name for name in ROOT_PACKAGES if name not in resolved_names]
    if missing_roots:
        raise RuntimeError(
            "官方索引中缺少抓包根包：" + "、".join(missing_roots)
        )
    packages = []
    for record in resolved:
        if not record.sha256 or len(record.sha256) != 64:
            raise RuntimeError(f"OpenWrt 索引缺少有效 SHA256：{record.name}")
        if record.size <= 0:
            raise RuntimeError(f"OpenWrt 索引缺少有效文件大小：{record.name}")
        if Path(record.filename).name != record.filename or "\\" in record.filename:
            raise RuntimeError(f"OpenWrt 索引包含不安全文件名：{record.filename}")
        destination = ipk_dir / record.filename
        if not destination.is_file():
            _download_file(record.url, destination)
        valid, reason = verify_package_file(destination, record.size, record.sha256)
        if not valid:
            destination.unlink(missing_ok=True)
            raise RuntimeError(reason)
        packages.append({
            "name": record.name,
            "version": record.version,
            "architecture": record.architecture,
            "feed": record.feed,
            "filename": record.filename,
            "relative_path": str(destination.relative_to(profile_dir)).replace("\\", "/"),
            "url": record.url,
            "size": record.size,
            "installed_size": record.installed_size,
            "sha256": record.sha256,
            "depends": list(record.depends),
        })
    manifest = {
        "schema_version": 1,
        "package_system": "opkg",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": {"base_url": OFFICIAL_BASE, "distribution": "official-openwrt"},
        "device_profile": dict(profile),
        "roots": list(ROOT_PACKAGES),
        "indexes": indexes,
        "packages": packages,
        "unresolved_requirements": list(unresolved),
    }
    manifest_path = profile_dir / "manifest.json"
    temp_path = manifest_path.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp_path.replace(manifest_path)
    return manifest_path


def _safe_segment(value):
    text = str(value or "")
    return bool(text and text not in {".", ".."} and Path(text).name == text and "\\" not in text)


def _download_bytes(url):
    request = urllib.request.Request(url, headers={"User-Agent": "WinBox-OpenWrt-Packages/1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def _download_file(url, destination):
    destination = Path(destination)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False) as temp:
            temp_path = Path(temp.name)
            request = urllib.request.Request(url, headers={"User-Agent": "WinBox-OpenWrt-Packages/1"})
            with urllib.request.urlopen(request, timeout=120) as response:
                shutil.copyfileobj(response, temp)
        temp_path.replace(destination)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="准备 WinBox OpenWrt 离线抓包依赖")
    parser.add_argument("--release", required=True)
    parser.add_argument("--target", required=True, help="例如 mediatek/filogic")
    parser.add_argument("--arch", required=True, help="例如 aarch64_cortex-a53")
    parser.add_argument("--output", default="bin/openwrt_packages")
    args = parser.parse_args(argv)
    path = fetch_profile(
        {"release": args.release, "target": args.target, "package_architecture": args.arch},
        args.output,
    )
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
