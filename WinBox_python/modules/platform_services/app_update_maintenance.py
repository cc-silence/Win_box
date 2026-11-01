"""\u81ea\u8eab\u66f4\u65b0\u540e\u53f0\u7ef4\u62a4\u4e0e\u5b89\u88c5\u5668\u5171\u7528\u6392\u4ed6\u9501\u3002"""
from contextlib import contextmanager
from pathlib import Path

@contextmanager
def installation_lock(root):
    """\u62d2\u7edd\u94fe\u63a5\u76ee\u5f55\uff0c\u4e0d\u7b49\u5f85\u6b63\u5728\u6267\u884c\u7684\u5b89\u88c5\u3002"""
    import msvcrt
    cache=Path(root)/'.winbox-update';path=cache/'install.lock'
    for item in (cache,path):
        if item.is_symlink() or item.exists() and getattr(item.stat(),'st_file_attributes',0)&0x400:
            raise ValueError('Linked installation lease')
    lock=path.open('a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:lock.close();raise
    try:yield
    finally:lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1);lock.close()
