"""常用管理工具目录与只读检测，不执行安装或无线操作。"""
from dataclasses import dataclass
import re

from .command_runner import require_command_completion
from .models import DependencyInfo, DependencyState


@dataclass(frozen=True)
class CommonTool:
    key: str
    title: str
    package: str
    description: str
    command: str = ''


TOOLS = (
    CommonTool('iw', '无线管理工具', 'iw', '查看与管理无线接口、信道及驱动能力。卸载可能影响其他无线管理功能。', 'iw'),
    CommonTool('iwinfo', '无线信息查询', 'iwinfo', '查看无线名称、信号强度与加密信息。卸载可能影响网页无线信息显示。', 'iwinfo'),
    CommonTool('luci_commands', '网页自定义命令', 'luci-app-commands', '在路由器网页中保存并执行命令，不是交互式终端。命令权限较高，请仅保存可信命令。'),
    CommonTool('luci_base_zh', '网页简体中文', 'luci-i18n-base-zh-cn', '路由器网页基础功能的简体中文翻译，不改变 WinBox 的语言。'),
    CommonTool('luci_commands_zh', '自定义命令简体中文', 'luci-i18n-commands-zh-cn', '路由器网页“自定义命令”的简体中文翻译；安装时可能连带安装该功能。'),
)
TOOL_BY_KEY = {tool.key: tool for tool in TOOLS}
TOOL_KEYS = frozenset(TOOL_BY_KEY)


def check_tools(runner, keys, cancel_event=None):
    """固定白名单探测；超时或包数据库异常保留未知，不能误报缺失。"""
    tools = tuple(tool for tool in TOOLS if tool.key in keys)
    packages = None
    package_error = ''
    if any(not tool.command for tool in tools):
        try:
            result = runner.run('dependency_common_packages',
                "if command -v opkg >/dev/null 2>&1; then printf '__OPKG__\\n'; opkg list-installed && printf '__PACKAGES_END__\\n'; "
                "elif command -v apk >/dev/null 2>&1; then printf '__APK__\\n'; apk info && printf '__PACKAGES_END__\\n'; else exit 45; fi",
                timeout=15, cancel_event=cancel_event, output_limit=256 * 1024)
            require_command_completion(result)
            if result.exit_code != 0:
                raise ValueError('软件包清单读取失败')
            lines = (result.stdout or '').splitlines()
            if not lines or lines[0] not in {'__OPKG__', '__APK__'} or len(lines) < 3 or lines[-1] != '__PACKAGES_END__':
                raise ValueError('软件包清单格式无法确认')
            pattern = r'([A-Za-z0-9][A-Za-z0-9+_.-]*) - \S+' if lines[0] == '__OPKG__' else r'([A-Za-z0-9][A-Za-z0-9+_.-]*)'
            matches = [re.fullmatch(pattern, line.strip()) for line in lines[1:-1] if line.strip()]
            if not matches or not all(matches):
                raise ValueError('软件包清单格式无法确认')
            packages = {match[1] for match in matches}
        except InterruptedError:
            raise
        except Exception as exc:
            _propagate_disconnect_or_cancel(runner, cancel_event)
            package_error = '软件包检测失败：' + type(exc).__name__
    rows = []
    for tool in tools:
        state = DependencyState.UNKNOWN
        detail = package_error
        if tool.command:
            try:
                result = runner.run('dependency_common_' + tool.key,
                    'p=$(command -v ' + tool.command + ' 2>/dev/null); '
                    '[ -n "$p" ] && [ -x "$p" ] && echo READY || echo MISSING',
                    timeout=10, cancel_event=cancel_event)
                require_command_completion(result)
                if result.exit_code == 0 and result.stdout.strip() in {'READY', 'MISSING'}:
                    state = DependencyState.READY if result.stdout.strip() == 'READY' else DependencyState.MISSING
                detail = '命令可用' if state == DependencyState.READY else '未找到可执行命令' if state == DependencyState.MISSING else '命令检测结果无法确认'
            except InterruptedError:
                raise
            except Exception as exc:
                _propagate_disconnect_or_cancel(runner, cancel_event)
                detail = '命令检测失败：' + type(exc).__name__
        elif packages is not None:
            state = DependencyState.READY if tool.package in packages else DependencyState.MISSING
            detail = '软件包已安装；网页实际显示取决于 LuCI 和语言设置' if state == DependencyState.READY else '软件包未安装'
        rows.append(DependencyInfo(tool.key, tool.title, state,
            (tool.package,) if state == DependencyState.MISSING else (), detail))
    return tuple(rows)


def _propagate_disconnect_or_cancel(runner, cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError('常用工具检测已取消。')
    ssh = getattr(runner, 'ssh_client', None)
    if ssh is not None and ssh.connected is False:
        raise RuntimeError('路由器连接已断开，请重新登录。')
