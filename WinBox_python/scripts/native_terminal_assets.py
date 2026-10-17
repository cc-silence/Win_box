"""\u539f\u751f\u7ec8\u7aef\u5e93\u4e0e\u56fa\u5b9a\u6e90\u7801\u7684\u53d1\u5e03\u4e00\u81f4\u6027\u68c0\u67e5\u3002"""
import hashlib
import json
from pathlib import Path


def verify_native_terminal(package, source_root):
    """\u6838\u5bf9 DLL\u3001\u8bb8\u53ef\u548c\u6e90\u7801\u54c8\u5e0c\uff0c\u62d2\u7edd\u6f0f\u88c5\u6216\u6df7\u7528\u65e7\u4ea7\u7269\u3002"""
    folder=Path(package)/'bin/router_terminal'
    manifest=json.loads((folder/'build-manifest.json').read_text(encoding='utf-8'))
    if hashlib.sha256((folder/'winbox_terminal.dll').read_bytes()).hexdigest()!=manifest['dll_sha256']:
        raise RuntimeError('Native terminal DLL does not match its build manifest')
    source=Path(source_root)/'native/router_terminal'
    actual={path.relative_to(source).as_posix():hashlib.sha256(path.read_bytes()).hexdigest() for path in source.rglob('*') if path.is_file()}
    if actual!=manifest['source_sha256']:
        raise RuntimeError('Native terminal sources changed; rebuild with scripts/build_native_terminal.py')
    for name in ('kodoterm','libvterm'):
        if (folder/(name+'-LICENSE.txt')).read_bytes()!=(source/'vendor'/name/'LICENSE').read_bytes():
            raise RuntimeError('Native terminal license missing or mismatched: '+name)
