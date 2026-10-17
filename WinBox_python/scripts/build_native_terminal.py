"""\u4f7f\u7528\u5339\u914d\u7684 Qt SDK \u548c MSVC \u6784\u5efa\u539f\u751f\u7ec8\u7aef\uff0c\u5931\u8d25\u4e0d\u8986\u76d6\u5df2\u6709\u5e93\u3002"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from PySide6.QtCore import qVersion

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'native/router_terminal'


def build(qt_sdk):
    """\u5728\u9694\u79bb\u76ee\u5f55\u7f16\u8bd1\uff0c\u6210\u529f\u540e\u53d1\u5e03 DLL\u3001\u6765\u6e90\u548c\u8bb8\u53ef\u8bc1\u3002"""
    started = time.monotonic()
    sdk = Path(qt_sdk).resolve()
    qmake = sdk / 'bin/qmake.exe'
    vcvars = Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'Microsoft Visual Studio/2022/BuildTools/VC/Auxiliary/Build/vcvars64.bat'
    for path in (qmake, vcvars, SOURCE / 'terminal.pro'):
        if not path.is_file():
            raise FileNotFoundError(str(path))
    version = subprocess.check_output([str(qmake), '-query', 'QT_VERSION'], timeout=15, creationflags=subprocess.CREATE_NO_WINDOW).decode('ascii').strip()
    if version != qVersion():
        raise RuntimeError('Qt SDK version does not match PySide6: '+version+' / '+qVersion())
    build_dir = ROOT / '.codex-build/native-terminal'
    build_dir.mkdir(parents=True, exist_ok=True)
    script = build_dir / 'build.cmd'
    script.write_bytes(('@echo off\r\ncall "'+str(vcvars)+'" > build-env.log 2>&1\r\nif errorlevel 1 exit /b %errorlevel%\r\n"'+str(qmake)+'" "'+str(SOURCE/'terminal.pro')+'"\r\nif errorlevel 1 exit /b %errorlevel%\r\nnmake /NOLOGO\r\nexit /b %errorlevel%\r\n').encode('ascii'))
    with (build_dir / 'build.log').open('wb') as log:
        result = subprocess.run(['cmd.exe', '/d', '/c', str(script)], cwd=build_dir, stdout=log, stderr=subprocess.STDOUT, timeout=300, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('Native terminal compilation failed; inspect '+str(build_dir/'build.log'))
    dll = build_dir / 'winbox_terminal.dll'
    data = dll.read_bytes()
    hashes = {str(path.relative_to(SOURCE)).replace('\\','/'): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(SOURCE.rglob('*')) if path.is_file()}
    manifest = {'qt_version': version, 'dll_sha256': hashlib.sha256(data).hexdigest(), 'source_sha256': hashes, 'upstream': json.loads((SOURCE/'upstream.json').read_text(encoding='utf-8'))}
    destination = ROOT / 'bin/router_terminal'
    destination.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix='.native-terminal-', suffix='.dll', dir=destination)
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.replace(temporary, destination/'winbox_terminal.dll')
    finally:
        if Path(temporary).exists():Path(temporary).unlink()
    (destination/'build-manifest.json').write_text(json.dumps(manifest, indent=2)+'\n',encoding='utf-8')
    for package in ('kodoterm','libvterm'):
        (destination/(package+'-LICENSE.txt')).write_bytes((SOURCE/'vendor'/package/'LICENSE').read_bytes())
    report = {'success':True,'dll_bytes':len(data),'seconds':round(time.monotonic()-started,2),'output':str(destination/'winbox_terminal.dll')}
    (build_dir/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--qt-sdk',default=os.environ.get('WINBOX_QT_SDK'))
    args=parser.parse_args()
    if not args.qt_sdk:parser.error('--qt-sdk must point to the matching MSVC Qt SDK')
    build(args.qt_sdk)
