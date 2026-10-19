"""系统清理隔离宿主：隐藏窗口、有界等待、取消和异常收尾。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

WORKER_ARG = '--cleanup-volume-worker'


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
                            raise TimeoutError('系统处理器未及时收尾，请重新扫描核对结果。')
                    time.sleep(0.05)
                if stop.exists() and operation == 'scan':
                    if cancel.is_set():
                        raise InterruptedError("已取消系统扫描。")
                    raise TimeoutError("系统扫描超时，请稍后重试。")
                if not result.is_file() or result.stat().st_size > 32768:
                    raise OSError(f'Windows 清理处理器异常退出（{process.returncode}）。')
                data = json.loads(result.read_text(encoding='utf-8'))
                if not data.get('ok') or process.returncode:
                    raise OSError(data.get('error') or '系统清理失败。')
                value = data['value']
                if not isinstance(value, dict) or any(type(value.get(k)) is not int or value[k] < 0 for k in ('count','size')):
                    raise ValueError('系统清理返回的统计无效。')
                if stop.exists():
                    value['cancelled'] = True
                    value['note'] = value.get('note','') + " 操作已中止，请重新扫描。"
                return value
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)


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
