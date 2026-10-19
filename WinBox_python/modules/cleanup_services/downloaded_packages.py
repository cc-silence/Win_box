"""WinBox 下载包清理策略：复用下载设置，保护未完成任务和断点。"""
import json
import os
from pathlib import Path
from modules.config_manager import BASE_DIR, DownloadConfigManager
from modules.update_services.update_settings_manager import UpdateSettingsManager
from .catalog import FileRule
from .custom_paths import validate_directory, hard_protected_paths
from modules.platform_services.cleanup_file_ops import within

KEY='winbox_packages'


class DownloadedPackagePolicy:
    """在公共文件清单中扫描，删除仍复用文件身份复核和占用保护。"""
    def __init__(self, manager=None, settings=None, state_path=None, busy=None, enabled=True):
        self.manager=manager or DownloadConfigManager()
        self.settings=settings or UpdateSettingsManager()
        self.state_path=Path(state_path) if state_path is not None else BASE_DIR/'config/download_state.json'
        self.busy=busy or (lambda:False)
        self.enabled=enabled
        self._plans={}
        self.root=None
        self.extensions=()
        self.blocked=set()
        self._state_signature=None

    def current_root(self):
        """只读最新双份配置，按下载器同一规则解析实际目录，不回写迁移。"""
        try:
            config=self.manager.load(migrate=False)
            root=self.manager.normalized_download_dir(config.get('download','download_dir',fallback=''))
            return validate_directory(str(root))
        except Exception as exc:
            raise ValueError('无法读取安全的 WinBox 下载目录：'+str(exc)) from exc

    def _check_idle(self):
        if self.busy():
            raise ValueError('WinBox 仍有活跃下载，请等待下载完成或暂停后重新扫描。')

    @staticmethod
    def _path_key(path):
        return os.path.normcase(os.path.abspath(path))

    def _refresh_state(self):
        """状态有变化时才重读；损坏时拒绝清理，不把未完成任务当垃圾。"""
        try:
            info=self.state_path.stat()
        except FileNotFoundError:
            self.blocked=set();self._state_signature=None
            return
        signature=(info.st_mtime_ns,info.st_size)
        if signature==self._state_signature:return
        if info.st_size>2*1024*1024:
            raise ValueError('下载状态文件过大，已跳过安装包清理。')
        try:
            data=json.loads(self.state_path.read_text(encoding='utf-8'))
            if not isinstance(data,dict):raise ValueError('Invalid state')
            blocked=set()
            for name in ('active','paused'):
                group=data.get(name,{})
                if not isinstance(group,dict):raise ValueError('Invalid task group')
                for task in group.values():
                    if not isinstance(task,dict):raise ValueError('Invalid task')
                    directory=task.get('save_dir')
                    if not directory or not Path(directory).is_absolute():raise ValueError('Invalid task directory')
                    blocked.add(self._path_key(directory))
        except (ValueError,UnicodeError) as exc:
            raise ValueError('下载状态文件无法确认，请重新扫描或检查下载任务。') from exc
        self.blocked=blocked;self._state_signature=signature

    def prepare(self, engine, cancel, deadline):
        """只扫描下载根目录和一层软件目录，不进入解压后的程序子目录。"""
        from .engine import guard, linked
        if not self.enabled:
            engine.stats[KEY].update(pending=True,state="勾选后扫描")
            return ()
        self._check_idle()
        self._plans.clear()
        self.root=self.current_root()
        self.extensions=self._extensions()
        self._refresh_state()
        engine.stats[KEY]['detail']='实际下载目录：'+str(self.root)
        rules=[]
        if self.root.is_dir():
            roots=[self.root]
            with os.scandir(self.root) as entries:
                for entry in entries:
                    guard(cancel,deadline)
                    if entry.is_dir(follow_symlinks=False) and not linked(entry.path):roots.append(Path(entry.path))
            for root in roots:
                if not self._directory_blocked(root):
                    rules.append(FileRule(str(root),tuple('*'+ext for ext in self.extensions),False))
        return tuple(rules)

    def protected(self, engine):
        """仅为已确认的下载根目录放行，系统、程序和凭据仍保护。"""
        if self.root is None:return engine.protected
        return tuple(p for p in engine.protected if not within(self.root,p)) + tuple(map(str,hard_protected_paths()))

    def _directory_blocked(self, root):
        key=self._path_key(root)
        if key in self.blocked:return True
        if key not in self._plans:
            with os.scandir(root) as entries:
                self._plans[key]=any(e.name.lower().endswith(('.winbox-download-plan.json','.winbox-download-plan.json.tmp')) for e in entries)
        return self._plans[key]

    def accepts(self, path, root):
        """扫描和删除前共用断点、任务状态和目录层级校验。"""
        self._check_idle();self._refresh_state()
        path,root=Path(path),Path(root)
        if root!=self.root and root.parent!=self.root:return False
        if path.parent!=root or self._directory_blocked(root):return False
        if not any(path.name.lower().endswith(ext) for ext in self.extensions):return False
        return not os.path.lexists(str(path)+'.aria2')

    def before_clean(self, engine, cancel, deadline):
        """使用前重新校验配置；目录或包类型有变化则要求重扫描。"""
        self._check_idle()
        if self.current_root()!=self.root or self._extensions()!=self.extensions:
            raise ValueError('WinBox 下载目录或安装包类型已变化，请重新扫描。')
        self._refresh_state()
        self._plans.clear()

    def _extensions(self):
        allowed={".exe",".msi",".zip",".7z",".rar",".xpi",".msu",".cab",".iso",".msix",".msixbundle",".appx",".appxbundle",".tar.gz",".tgz"}
        return tuple(ext for ext in self.settings.package_extensions() if ext in allowed)
