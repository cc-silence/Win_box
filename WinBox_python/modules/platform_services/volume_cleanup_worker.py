"""系统清理隔离宿主：隐藏窗口、有界等待、取消和异常收尾。"""
import json
import ctypes
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

WORKER_ARG = '--cleanup-volume-worker'
ADMIN_KEYS = frozenset(('system_updates', 'old_drivers', 'delivery_cache', 'defender_cleanup'))


class CleanupElevationError(OSError):
    pass


def _needs_elevation(key):
    return key in ADMIN_KEYS and not bool(ctypes.windll.shell32.IsUserAnAdmin())


def _run_elevated(command, root, cancel, timeout, working_directory):
    from .update_elevation import run_elevated_update
    stop = root / 'cancel'
    limit = time.monotonic() + timeout
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='cleanup-elevation') as executor:
        future = executor.submit(run_elevated_update, command[0], subprocess.list2cmdline(command[1:]),
                                 timeout_ms=int((timeout + 15) * 1000), show_window=False,
                                 working_directory=str(working_directory))
        while not future.done():
            if (cancel.is_set() or time.monotonic() >= limit) and not stop.exists():
                stop.touch()
            time.sleep(0.05)
        started, code = future.result()
    if not started:
        if code == 1223:
            raise CleanupElevationError('\u5df2\u53d6\u6d88\u7ba1\u7406\u5458\u6388\u6743\uff0c\u8bf7\u91cd\u65b0\u626b\u63cf\u540e\u91cd\u8bd5\u3002')
        raise CleanupElevationError(f'\u65e0\u6cd5\u83b7\u5f97\u7ba1\u7406\u5458\u6743\u9650\uff08\u9519\u8bef\u7801 {code}\uff09\uff0c\u8bf7\u91cd\u8bd5\u3002')
    return code


def run_volume_cleanup(key, operation, expected, cancel, deadline):
    """后台调用子进程；只返回有效结果，失败不伪装成功。"""
    from .runtime import windowless_worker_executable, subprocess_creationflags
    from modules.config_manager import BASE_DIR
    if cancel.is_set():
        raise InterruptedError('已取消系统清理。')
    timeout = min(180, deadline - time.monotonic())
    if timeout <= 0:
        raise TimeoutError('系统清理超时。')
    with tempfile.TemporaryDirectory(prefix='WinBox-volume-') as tmp:
        root = Path(tmp)
        request, result, stop = root/'request.json', root/'result.json', root/'cancel'
        request.write_text(json.dumps(dict(key=key, operation=operation, expected=expected, timeout=timeout)),encoding='utf-8')
        command = [str(windowless_worker_executable())]
        if not getattr(sys, 'frozen', False):
            command.append(str(BASE_DIR/'main.py'))
        command.extend([WORKER_ARG, str(root)])
        if _needs_elevation(key):
            returncode = _run_elevated(command, root, cancel, timeout, BASE_DIR)
        else:
            with (root/'worker.log').open('wb') as log:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                           creationflags=subprocess_creationflags(), cwd=str(BASE_DIR))
                stopped = None
                try:
                    limit = time.monotonic() + timeout
                    while process.poll() is None:
                        if cancel.is_set() or time.monotonic() >= limit:
                            if stopped is None:
                                stop.touch()
                                stopped = time.monotonic()
                            if time.monotonic() - stopped >= 10:
                                raise TimeoutError('\u7cfb\u7edf\u5904\u7406\u5668\u672a\u53ca\u65f6\u6536\u5c3e\uff0c\u8bf7\u91cd\u65b0\u626b\u63cf\u6838\u5bf9\u7ed3\u679c\u3002')
                        time.sleep(0.05)
                    returncode = process.returncode
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=3)
        if stop.exists() and operation == 'scan':
            if cancel.is_set():
                raise InterruptedError("\u5df2\u53d6\u6d88\u7cfb\u7edf\u626b\u63cf\u3002")
            raise TimeoutError("\u7cfb\u7edf\u626b\u63cf\u8d85\u65f6\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002")
        if not result.is_file() or result.stat().st_size > 32768:
            raise OSError(f'Windows \u6e05\u7406\u5904\u7406\u5668\u5f02\u5e38\u9000\u51fa\uff08{returncode}\uff09\u3002')
        data = json.loads(result.read_text(encoding='utf-8'))
        if not data.get('ok') or returncode:
            raise OSError(data.get('error') or '\u7cfb\u7edf\u6e05\u7406\u5931\u8d25\u3002')
        value = data['value']
        if not isinstance(value, dict) or any(type(value.get(k)) is not int or value[k] < 0 for k in ('count','size')):
            raise ValueError('\u7cfb\u7edf\u6e05\u7406\u8fd4\u56de\u7684\u7edf\u8ba1\u65e0\u6548\u3002')
        if stop.exists():
            value['cancelled'] = True
            value['note'] = value.get('note','') + " \u64cd\u4f5c\u5df2\u4e2d\u6b62\uff0c\u8bf7\u91cd\u65b0\u626b\u63cf\u3002"
        return value


def run_worker(argv):
    """主入口在 Qt 初始化前分流，无界面执行一次请求并原子写回结果。"""
    index = argv.index(WORKER_ARG)
    if len(argv) != index + 2:
        return 2
    root = Path(argv[index+1])
    result = root/'result.json'
    try:
        request = root/'request.json'
        if not root.is_dir() or request.stat().st_size > 32768:
            return 2
        data = json.loads(request.read_text(encoding='utf-8'))
        from .volume_cleanup_native import execute
        value = execute(data['key'], data['operation'], data.get('expected'), root/'cancel', max(1,min(180,float(data['timeout']))))
        outcome = dict(ok=True, value=value)
    except Exception as exc:
        outcome = dict(ok=False, error=str(exc))
    pending = result.with_suffix('.tmp')
    pending.write_text(json.dumps(outcome, ensure_ascii=True),encoding='utf-8')
    os.replace(pending,result)
    return 0 if outcome['ok'] else 1
