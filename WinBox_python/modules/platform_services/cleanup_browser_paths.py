"""经用户指定的便携浏览器布局；只返回缓存子目录，不开放整个配置目录。"""
from pathlib import Path

def portable_firefox_cache_paths(roots=None):
    """识别 simproxy 的安装标记，兼容配置和运行副本；不读取密码或浏览历史。"""
    if roots is None:
        roots=(Path("C:/software/simproxy"),)
    paths=[]
    for root in map(Path,roots):
        if not (root/"firefox/firefox.exe").is_file():
            continue
        for profiles in ("config/profiles","config/runtime/firefox-profiles"):
            if (root/profiles).is_dir():
                for name in ("cache2","startupCache","shader-cache","thumbnails"):
                    paths.append(str(root/profiles/"*"/name))
    return tuple(paths)
