"""发布编排、缓存边界与计时；不导入 GUI，不修改源码配置。"""

import argparse
import hashlib
import importlib.metadata
import json
import marshal
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path


def source_inventory(build):
    """返回构建输入的路径、大小和纳秒时间，用于检测构建期间的修改。"""
    result = {}
    for name in ("main.py", "WinBox.spec", "requirements-build.txt", "icon.ico",
                 "modules", "scripts", "native/update_launcher", "release_defaults",
                 *(name for name in build.EDITABLE_RESOURCE_DIRS if name != "config")):
        base = build.ROOT_DIR / name
        for path in ([base] if base.is_file() else base.rglob("*")):
            relative = path.relative_to(build.ROOT_DIR)
            if "__pycache__" in relative.parts or path.suffix == ".pyc" or build.is_removed_crack_resource(relative):
                continue
            if path.is_file():
                stat = path.stat()
                result[relative.as_posix()] = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    from scripts.release_config import official_config_sources
    for path in official_config_sources(build.ROOT_DIR).values():
        stat = path.stat()
        result[path.relative_to(build.ROOT_DIR).as_posix()] = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return result


def prepare_cache(build, inputs, clean):
    """校验固定依赖并按环境、spec 和源码清单失效缓存；文件更新仍由 PyInstaller 检查。"""
    for line in (build.ROOT_DIR / "requirements-build.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, expected = line.strip().split("==")
        try:
            actual = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError as exc:
            raise build.BuildError(f"Missing build dependency {name}; install requirements-build.txt.") from exc
        if actual != expected:
            raise build.BuildError(f"Build dependency {name}: expected {expected}, got {actual}; install requirements-build.txt.")
    if platform.python_version() != "3.10.11":
        raise build.BuildError("Build requires Python 3.10.11; select the pinned build environment.")
    context = {
        "python": [sys.executable, sys.version, sys.prefix],
        "environment": sorted((dist.metadata["Name"], dist.version) for dist in importlib.metadata.distributions()),
        "hooks": [(str(path), path.stat().st_size, path.stat().st_mtime_ns)
                  for name in ("PyInstaller", "pyinstaller-hooks-contrib")
                  for dist in [importlib.metadata.distribution(name)]
                  for item in (dist.files or [])
                  if str(item).endswith(".py") and "hook" in str(item)
                  for path in [Path(dist.locate_file(item))]],
        "policy": {name: hashlib.sha256((build.ROOT_DIR / name).read_bytes()).hexdigest()
                   for name in ("WinBox.spec", "requirements-build.txt", "scripts/release_resources.py")},
        # 增删模块也要重建依赖图；普通源码更新走 PyInstaller 的原生时间检查。
        "modules": sorted(name for name in inputs if name.endswith(".py")),
    }
    fingerprint = hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()
    cache = build.ROOT_DIR / "build" / "release-context.txt"
    previous = cache.read_text(encoding="ascii").strip() if cache.is_file() else None
    if clean or previous != fingerprint:
        build.log("invalidate analysis cache: explicit clean or changed environment/spec/module inventory")
        build.remove_path(build.ROOT_DIR / "build" / "WinBox")
    else:
        build.log("reuse PyInstaller cache; native input checks remain enabled")
    cache.parent.mkdir(exist_ok=True)
    cache.write_text(fingerprint + "\n", encoding="ascii")


def verify_frozen_sources(build):
    """对照最终 EXE 的本项目代码对象与当前源码，拒绝缓存陈旧或已删除模块。"""
    from PyInstaller.archive.readers import CArchiveReader

    count = 0
    for executable, entry in ((build.PACKAGE_DIR / "WinBox.exe", "main.py"),
                              (build.RESOURCES_DIR / "WinBoxScriptHost.exe", "scripts/script_host_main.py")):
        archive = CArchiveReader(str(executable))
        frozen = marshal.loads(archive.extract(Path(entry).stem))
        if frozen != compile((build.ROOT_DIR / entry).read_bytes(), frozen.co_filename, "exec"):
            raise build.BuildError(f"Frozen entry differs from source: {entry}; rebuild with --clean.")
        pyz = archive.open_embedded_archive(next(name for name in archive.toc if name.endswith(".pyz")))
        for name in pyz.toc:
            if name not in ("modules", "scripts") and not name.startswith(("modules.", "scripts.")):
                continue
            path = build.ROOT_DIR.joinpath(*name.split("."))
            frozen = pyz.extract(name)
            if frozen is None and path.is_dir() and not (path / "__init__.py").exists():
                continue  # PEP 420 命名空间包没有代码对象，但目录必须仍存在。
            path = path / "__init__.py" if path.is_dir() else path.with_suffix(".py")
            if not path.is_file() or frozen != compile(path.read_bytes(), frozen.co_filename, "exec"):
                raise build.BuildError(f"Frozen module differs from source: {name}; rebuild with --clean.")
            count += 1
    build.log(f"frozen source identity: {count} modules and both entry points matched")
    return count


def run(build, argv=None):
    """执行可观测发布流水线，返回退出码；阶段状态和完成标志写入独立 JSON。"""
    parser = argparse.ArgumentParser(description="Build, sanitize, smoke-test and CRC-verify a complete WinBox ZIP.")
    parser.add_argument("--clean", action="store_true", help="Discard PyInstaller analysis and binary caches.")
    parser.add_argument("--verify-full", action="store_true", help="Also check settings pages, LocalGPO self-test and sample scripts (network access).")
    parser.add_argument("--compresslevel", type=int, choices=range(1, 10), default=9,
                        help="ZIP compression level (1-9).")
    args = parser.parse_args(argv)
    started = datetime.now()
    clock = time.perf_counter()
    build.DIST_DIR.mkdir(exist_ok=True)
    logs_dir = build.ROOT_DIR / "build" / "release-logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    intermediate_dir = build.ROOT_DIR / "build" / "release-output"
    intermediate_dir.mkdir(parents=True, exist_ok=True)
    report = logs_dir / f"build_{started:%Y%m%d_%H%M%S}_{os.getpid()}.json"
    log_path = report.with_suffix(".log")
    state = dict(pid=os.getpid(), app_version=build.read_app_version(), started=started.isoformat(),
                 deadline=(started + timedelta(minutes=30)).isoformat(),
                 command=[sys.executable, "scripts/build_release.py", *(sys.argv[1:] if argv is None else argv)],
                 log=str(log_path), status="running", options=vars(args), phases=[])

    def record():
        report.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def phase(name, action):
        if time.perf_counter() - clock > 1800:
            raise build.BuildError("Release exceeded its 30 minute deadline.")
        state["phase"] = name
        record()
        build.log(f"phase start: {name}")
        phase_clock = time.perf_counter()
        try:
            return action()
        finally:
            elapsed = round(time.perf_counter() - phase_clock, 3)
            state["phases"].append(dict(name=name, seconds=elapsed))
            record()
            build.log(f"phase end: {name}: {elapsed:.3f}s")

    # 操作系统文件锁随进程退出释放，不因中断留下无法恢复的陈旧锁。
    import msvcrt
    lock = (logs_dir / ".release.lock").open("a+b")
    try:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        build.log("Another release pipeline owns build/release-logs/.release.lock; no outputs changed.")
        return 1
    record()
    exit_code = 1
    try:
        from scripts.build_native_updater import ensure_native_updater
        phase("native_update_launcher", ensure_native_updater)
        inputs = phase("source_snapshot", lambda: source_inventory(build))
        state["source_inventory_digest"] = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        phase("environment_cache", lambda: prepare_cache(build, inputs, args.clean))
        phase("clean_release", build.clean_old_outputs)

        def pyinstaller():
            command = [sys.executable, "-m", "PyInstaller", build.SPEC_FILE.name, "--noconfirm",
                       "--distpath", str(intermediate_dir)]
            if args.clean:
                command.append("--clean")
            with log_path.open("w", encoding="utf-8") as output:
                process = subprocess.Popen(command, cwd=build.ROOT_DIR, stdout=output, stderr=subprocess.STDOUT,
                                           env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"))
                state["build_pid"] = process.pid
                record()
                try:
                    code = process.wait(timeout=max(1, 1800 - (time.perf_counter() - clock)))
                except subprocess.TimeoutExpired:
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], timeout=15, check=True)
                    process.wait(timeout=15)
                    raise
                state["build_exit_code"] = code
                if code:
                    raise build.BuildError(f"PyInstaller exited {code}; inspect {log_path}")

        phase("pyinstaller", pyinstaller)
        phase("publish_release_directory", lambda: build.move_directory(
            intermediate_dir / build.APP_NAME, build.PACKAGE_DIR))
        for action in (build.postprocess_package,
                       build.make_package_paths_portable, build.clean_package_runtime_state,
                       build.remove_unused_qt_dlls):
            phase(action.__name__, action)
        state["frozen_modules"] = phase("frozen_source_identity", lambda: verify_frozen_sources(build))
        phase("gui_smoke", lambda: build.verify_gui_smoke_test(args.verify_full))
        phase("script_host", lambda: build.verify_script_host(args.verify_full))
        if args.verify_full:
            phase("local_gpo_self_test", build.verify_local_gpo_hidden_entry)
        # 验证放在烟测后，防止启动迁移意外污染最终交付配置。
        for action in (build.verify_release_default_config, build.verify_required_paths, build.verify_config_script_references,
                       build.verify_config_resource_references, build.verify_network_bat_curl_usage):
            phase(action.__name__, action)
        if phase("source_recheck", lambda: source_inventory(build)) != inputs:
            raise build.BuildError("Build inputs changed during packaging; rerun with stable sources/configuration.")
        from scripts.app_update_catalog import write_baseline
        phase("app_update_baseline", lambda: write_baseline(build.PACKAGE_DIR, build.read_app_version()))
        archive = phase("zip_compress", lambda: build.make_zip(args.compresslevel))
        phase("zip_crc_inventory", lambda: build.verify_zip(archive))
        from scripts.app_update_release import write_release_descriptor
        descriptor = phase("app_update_descriptor", lambda: write_release_descriptor(archive, build.read_app_version()))
        state.update(update_descriptor=str(descriptor), zip_path=str(archive),
                     zip_bytes=archive.stat().st_size, status="passed")
        build.log(f"delivery: {archive} ({state['zip_bytes'] / 1024 / 1024:.2f} MiB)")

        exit_code = 0
    except (build.BuildError, OSError, ValueError, subprocess.SubprocessError) as exc:
        state.update(status="failed", error=str(exc))
        build.log(f"ERROR: {exc}")
    finally:
        state.update(exit_code=exit_code, completed=datetime.now().isoformat(),
                     total_seconds=round(time.perf_counter() - clock, 3))
        if state["status"] == "running":
            state["status"] = "failed"
        record()
        build.log(f"total: {state['total_seconds']:.3f}s; exit={exit_code}; timings: {report}")
        lock.close()
    return exit_code
