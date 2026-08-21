"""WinBox 配置分享包的公共 ZIP 归档层。

主要作用：统一处理 manifest.json、资源文件收集、ZIP 写入和资源恢复。
输入参数：调用方提供可移植路径解析器、包类型、配置数据和资源清单。
返回值：读取方法返回 manifest 字典；写入方法返回 None。
副作用：导出会创建分享包；导入会把包内资源写回 WinBox 程序目录。
调用限制：资源目标必须位于 APP_DIR 内，业务层负责构造自己的 manifest 和资源清单。
"""

import json
import hashlib
import zipfile
from datetime import datetime
from pathlib import Path

from modules.config_manager import BASE_DIR, make_portable_path


class SharePackageArchiveError(RuntimeError):
    """分享包归档、读取或资源恢复失败。"""


class SharePackageResourceTransaction:
    """管理一次导入中资源覆盖的可回滚事务。

    参数：resources 是已从分享包读取并校验过的 ``(target, content)`` 列表。
    返回值：apply() 返回写入、覆盖和跳过数量；commit()/rollback() 无返回值。
    副作用：apply() 可能写入 APP_DIR 内资源，rollback() 会恢复本次覆盖前的文件。
    调用限制：必须在设置窗口“确定”时 commit，点击“取消”时按导入相反顺序 rollback。
    """

    def __init__(self, resources):
        self._resources = list(resources)
        self._backups = []
        self._applied = False
        self._closed = False
        self._summary = {"written": 0, "replaced": 0, "skipped": 0, "failed": 0}

    def apply(self):
        """写入资源；同一目标内容相同则跳过，不同则备份后覆盖。"""
        if self._closed:
            raise SharePackageArchiveError("资源导入事务已经结束。")
        if self._applied:
            return dict(self._summary)
        written = replaced = skipped = 0
        try:
            for target, content in self._resources:
                target.parent.mkdir(parents=True, exist_ok=True)
                existed = target.is_file()
                if existed:
                    previous = target.read_bytes()
                    if hashlib.sha256(previous).digest() == hashlib.sha256(content).digest():
                        skipped += 1
                        continue
                    self._backups.append((target, previous))
                    replaced += 1
                else:
                    self._backups.append((target, None))
                    written += 1
                target.write_bytes(content)
        except OSError as exc:
            self.rollback()
            raise SharePackageArchiveError(f"无法写入导入资源：{exc}") from exc
        self._summary = {"written": written, "replaced": replaced, "skipped": skipped, "failed": 0}
        self._applied = True
        return dict(self._summary)

    def commit(self):
        """确认本次资源写入，丢弃内存备份。"""
        self._backups.clear()
        self._closed = True

    def rollback(self):
        """按相反顺序恢复覆盖前资源，并删除本次新建文件。"""
        if self._closed:
            return
        for target, previous in reversed(self._backups):
            try:
                if previous is None:
                    if target.exists():
                        target.unlink()
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(previous)
            except OSError:
                # 取消流程不能因为个别资源恢复失败中断其余恢复；调用方仍会恢复配置快照。
                continue
        self._backups.clear()
        self._closed = True


class SharePackageArchive:
    """为不同业务配置复用的分享包 ZIP 读写器。"""

    def __init__(self, resolve_path, base_path=BASE_DIR):
        """保存路径解析器和允许写入的程序根目录。"""
        self.resolve_path = resolve_path
        self.base_path = Path(base_path)

    @staticmethod
    def base_manifest(package_type):
        """创建带包类型和版本的公共 manifest 基础字段。"""
        return {
            "package_type": package_type,
            "version": 1,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }

    def add_resource(self, resources, seen, portable_path):
        """校验并追加一个位于 APP_DIR 内的资源文件。"""
        text = str(portable_path or "").strip()
        if not text:
            return
        source = self.resolve_path(text)
        if not source.is_file():
            raise SharePackageArchiveError(f"资源文件不存在：{text}")
        relative_path = self._relative_to_base(source)
        key = str(relative_path).replace("\\", "/")
        if key in seen:
            return
        seen.add(key)
        resources.append({
            "path": make_portable_path(source),
            "archive_path": "resources/" + key,
        })

    def write_package(self, package_path, manifest, resources):
        """写入 manifest 和资源文件，不修改业务配置。"""
        package = Path(package_path)
        package.parent.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                for resource in resources:
                    source = self.resolve_path(resource["path"])
                    archive.write(source, resource["archive_path"])
        except OSError as exc:
            raise SharePackageArchiveError(f"无法写入分享包：{exc}") from exc

    def read_package_and_restore_resources(self, package_path, expected_type):
        """读取指定包类型并立即恢复资源，供旧单项导入入口兼容使用。"""
        manifest, transaction = self.read_package(package_path, expected_type)
        transaction.apply()
        transaction.commit()
        return manifest

    def read_package(self, package_path, expected_type):
        """只读取并校验分享包，返回 manifest 和尚未写入磁盘的资源事务。"""
        package = Path(package_path)
        if not package.is_file():
            raise SharePackageArchiveError("分享包文件不存在。")
        try:
            with zipfile.ZipFile(package, "r") as archive:
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                if manifest.get("package_type") != expected_type:
                    raise SharePackageArchiveError("分享包类型不正确。")
                resources = self._read_resources(archive, manifest.get("resources", []))
                return manifest, SharePackageResourceTransaction(resources)
        except KeyError as exc:
            raise SharePackageArchiveError("分享包缺少 manifest.json。") from exc
        except (OSError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SharePackageArchiveError(f"无法读取分享包：{exc}") from exc

    def _read_resources(self, archive, resources):
        """校验并读取归档资源，暂不写入目标路径。"""
        if not isinstance(resources, list):
            raise SharePackageArchiveError("分享包资源清单无效。")
        names = set(archive.namelist())
        restored = []
        for resource in resources:
            if not isinstance(resource, dict):
                raise SharePackageArchiveError("分享包资源清单无效。")
            archive_path = str(resource.get("archive_path") or "")
            target_text = str(resource.get("path") or "")
            if not archive_path.startswith("resources/") or archive_path not in names:
                raise SharePackageArchiveError(f"分享包缺少资源：{archive_path}")
            target = self.resolve_path(target_text)
            self._ensure_safe_target(target)
            with archive.open(archive_path, "r") as source_file:
                restored.append((target, source_file.read()))
        return restored

    def _relative_to_base(self, path):
        try:
            return path.resolve(strict=False).relative_to(self.base_path.resolve(strict=False))
        except ValueError as exc:
            raise SharePackageArchiveError(f"资源必须位于 WinBox 程序目录内：{path}") from exc

    def _ensure_safe_target(self, target):
        try:
            target.resolve(strict=False).relative_to(self.base_path.resolve(strict=False))
        except ValueError as exc:
            raise SharePackageArchiveError(f"分享包资源写入位置不在 WinBox 目录内：{target}") from exc
