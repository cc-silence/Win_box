"""更新目录扫描的纯数据输入；配置加载和迁移只由调用线程执行。"""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from modules.platform_services.system_architecture import current_system_architecture


@dataclass(frozen=True)
class UpdateScanItem:
    """一个启用软件的独立节点和已标准化的方案判断，不持有配置管理器。"""
    node: dict
    has_update_plan: bool


@dataclass(frozen=True)
class UpdateScanInput:
    """一轮扫描的独占快照；节点深拷贝，后台仅访问内存和包目录。"""
    download_root: Path
    extensions: tuple[str, ...]
    default_position: str
    system_arch: str
    items: tuple[UpdateScanItem, ...]


class UpdateScanCancelled(Exception):
    """调用者主动取消；不继承 OSError，避免被目录容错分支吞掉。"""


class UpdateScanTimedOut(Exception):
    """协作检查发现扫描超过期限；单次阻塞文件操作不能被强行抢占。"""


def capture_update_scan_input(download_manager, software_manager, settings_manager):
    """在调用线程加载并迁移配置，返回完全独立的扫描输入。

    参数是页面现有的三个配置管理器；返回值不保留它们。此函数可能因旧配置迁移
    回写文件，必须在主线程调用。目录枚举和逐包文件状态检查留在扫描器中执行。
    """
    config = download_manager.load()
    root = Path(download_manager.normalized_download_dir(config['download'].get('download_dir', '')))
    software = deepcopy(software_manager.load())
    settings = settings_manager.load()
    items = []

    def collect(nodes):
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            if node.get('type') == 'folder':
                collect(node.get('children', []))
            elif node.get('type') == 'software' and node.get('enabled', True):
                update = node.get('update')
                # 只需区分 download_only；旧解压策略别名也都有方案，无需整理整套执行配置。
                strategy = update.get('strategy', 'download_only') if isinstance(update, dict) else 'download_only'
                items.append(UpdateScanItem(node, strategy != 'download_only'))

    collect(software.get('items', []))
    return UpdateScanInput(root, tuple(settings_manager.package_extensions(settings)),
                           settings_manager.default_position_id(settings),
                           current_system_architecture(), tuple(items))
