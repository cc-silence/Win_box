"""独立构建完整目录与 ZIP；记录阶段、退出码和期限，不访问 WinBox 工程。"""
import hashlib
import importlib.metadata
import json
import marshal
import os
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
sys.path.insert(0, str(ROOT))
from release_resources import verify_release_resources, verify_qt_dependencies
from modules.desktop_shell.application_identity import APP_VERSION, EXECUTABLE_NAME, PACKAGE_NAME


def source_digest():
    """源码清单用于检测构建期间的变化；运行配置及缓存不属于构建输入。"""
    digest = hashlib.sha256()
    paths = [ROOT / "main.py", ROOT / "CrackTool.spec", ROOT / "requirements-build.txt"]
    paths += sorted((ROOT / "modules").rglob("*.py"))
    paths += sorted((ROOT / "scripts").glob("*.py"))
    for path in paths:
        if path.name.startswith("test_"):
            continue
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def verify_frozen(package):
    """直接比对最终 EXE 中的项目代码对象，拒绝陈旧冻结缓存。"""
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(str(package / EXECUTABLE_NAME))
    entry = marshal.loads(archive.extract("main"))
    if entry != compile((ROOT / "main.py").read_bytes(), entry.co_filename, "exec"):
        raise RuntimeError("Frozen entry does not match source")
    pyz = archive.open_embedded_archive(next(n for n in archive.toc if n.endswith(".pyz")))
    count = 0
    for name in pyz.toc:
        if name != "modules" and not name.startswith("modules."):
            continue
        path = ROOT.joinpath(*name.split("."))
        frozen = pyz.extract(name)
        if frozen is None and path.is_dir() and not (path / "__init__.py").exists():
            continue
        path = path / "__init__.py" if path.is_dir() else path.with_suffix(".py")
        if not path.is_file() or frozen != compile(path.read_bytes(), frozen.co_filename, "exec"):
            raise RuntimeError("Frozen module mismatch: " + name)
        count += 1
    return count


def verify_no_user_config(package):
    """Release archives start without application preferences or task data."""
    for base in (package, package / "resources"):
        for name in ("config", "CrackToolData", ".split-backup"):
            if (base / name).exists():
                raise RuntimeError("User data must not be packaged: " + str(base / name))


def main():
    started = datetime.now()
    clock = time.monotonic()
    stamp = started.strftime("%Y%m%d_%H%M%S")
    logs = ROOT / "build/release-logs"
    logs.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(exist_ok=True)
    report = logs / ("build_" + stamp + "_" + str(os.getpid()) + ".json")
    log = report.with_suffix(".log")
    state = dict(pid=os.getpid(), started=started.isoformat(),
                 deadline=(started + timedelta(minutes=30)).isoformat(), command=sys.argv,
                 status="running", log=str(log), phases=[])

    def record():
        report.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def phase(name, action):
        if time.monotonic() - clock > 1800:
            raise TimeoutError("Build deadline exceeded")
        state["phase"] = name
        record()
        print("PHASE", name, flush=True)
        begin = time.monotonic()
        try:
            return action()
        finally:
            state["phases"].append({"name": name, "seconds": round(time.monotonic() - begin, 3)})
            record()

    import msvcrt
    lock = (logs / ".release.lock").open("a+b")
    try:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        raise RuntimeError("Another build is active")
    record()
    try:
        initial = phase("source_snapshot", source_digest)
        for name, expected in (("PyInstaller", "6.20.0"), ("PySide6", "6.3.0"),
                               ("pyinstaller-hooks-contrib", "2026.5")):
            if importlib.metadata.version(name) != expected:
                raise RuntimeError("Unexpected build dependency: " + name)
        if sys.version_info[:3] != (3, 10, 11):
            raise RuntimeError("Build requires Python 3.10.11")
        stage = ROOT / "build/release-output" / stamp
        stage.mkdir(parents=True)

        def compile_package():
            command = [sys.executable, "-m", "PyInstaller", "CrackTool.spec", "--noconfirm", "--distpath", str(stage)]
            with log.open("w", encoding="utf-8") as stream:
                process = subprocess.Popen(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT,
                    env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"),
                    creationflags=subprocess.CREATE_NO_WINDOW)
                state["build_pid"] = process.pid
                record()
                try:
                    code = process.wait(timeout=1500)
                except subprocess.TimeoutExpired:
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], check=True, timeout=15,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                    raise
                if code:
                    raise RuntimeError("PyInstaller failed: " + str(code))

        phase("pyinstaller", compile_package)
        package = stage / "CrackTool"

        def postprocess():
            for name in ("images", "themes", "bin"):
                shutil.move(str(package / "resources" / name), str(package / name))
            (package / "CrackTool.exe").rename(package / EXECUTABLE_NAME)
            verify_no_user_config(package)
        phase("postprocess", postprocess)
        verify_release_resources(path.relative_to(package) for path in package.rglob("*"))
        state["qt_binaries_checked"] = phase("qt_dependency_check", lambda: verify_qt_dependencies(package))
        state["frozen_modules"] = phase("frozen_source_identity", lambda: verify_frozen(package))
        import hashcat_release
        hashcat_release.PACKAGE_DIR = package
        phase("hashcat_inventory", hashcat_release.verify_packaged_hashcat)
        for name in ("7z.exe", "7z.dll"):
            if not (package / "bin/7zip" / name).is_file():
                raise RuntimeError("Missing archive tool: " + name)

        def smoke():
            with tempfile.TemporaryDirectory(prefix="cracktool-package-smoke-") as temporary:
                environment = dict(os.environ, QT_QPA_PLATFORM="offscreen",
                                   CRACKTOOL_USER_CONFIG_DIR=str(Path(temporary) / "user"),
                                   CRACKTOOL_CONFIG_DIR=str(Path(temporary) / "mirror"))
                subprocess.run([str(package / EXECUTABLE_NAME), "--smoke-test", "--smoke-test-worker"],
                               cwd=temporary, env=environment, check=True, timeout=75,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        import tempfile
        phase("five_pages_and_worker_smoke", smoke)
        if source_digest() != initial:
            raise RuntimeError("Source changed during build")
        verify_no_user_config(package)
        destination = DIST / PACKAGE_NAME
        if destination.exists():
            previous = ROOT / "build" / ("previous_release_" + stamp)
            destination.rename(previous)
        package.rename(destination)
        archive = DIST / (f"{PACKAGE_NAME}_v{APP_VERSION}_" + started.strftime("%Y%m%d_%H%M") + ".zip")
        if archive.exists():
            raise FileExistsError(archive)

        def compress():
            with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as output:
                for path in sorted(destination.rglob("*")):
                    if path.is_file():
                        output.write(path, Path(PACKAGE_NAME) / path.relative_to(destination))
        phase("zip_compress", compress)

        def verify_zip():
            with zipfile.ZipFile(archive) as zipped:
                bad = zipped.testzip()
                if bad:
                    raise RuntimeError("ZIP CRC failed: " + bad)
                names = set(zipped.namelist())
                for name in (EXECUTABLE_NAME, "bin/hashcat/hashcat.exe", "bin/7zip/7z.exe"):
                    if PACKAGE_NAME + "/" + name not in names:
                        raise RuntimeError("ZIP missing: " + name)
                forbidden = (PACKAGE_NAME + "/config/", PACKAGE_NAME + "/resources/config/")
                if any(name.startswith(forbidden) for name in names):
                    raise RuntimeError("ZIP contains application config")
                hashcat_release.verify_no_hashcat_cache(names)
                verify_release_resources(names)
        phase("zip_crc_inventory", verify_zip)
        state.update(status="passed", exit_code=0, zip_path=str(archive), zip_bytes=archive.stat().st_size)
        return 0
    except Exception as exc:
        state.update(status="failed", exit_code=1, error=str(exc))
        import traceback
        traceback.print_exc()
        return 1
    finally:
        state.update(completed=datetime.now().isoformat(), total_seconds=round(time.monotonic() - clock, 3))
        record()
        lock.close()


if __name__ == "__main__":
    raise SystemExit(main())
