"""一次点击的更新归档编排：下载、等待空闲、交给独立安装器。"""
import json
import re
import sys
from pathlib import Path
from PySide6.QtCore import QObject, Qt
from modules.common_widgets.task_progress_dialog import TaskProgressDialog
from modules.config_manager import BASE_DIR


class AutoUpdateArchive(QObject):
    """订阅真实任务结束信号，不轮询，不强制关闭用户任务。"""
    def __init__(self, presenter):
        super().__init__(presenter)
        self.presenter = presenter
        self.active = False
        self.dialog = None
        self._completion_checked = False
        presenter.stateChanged.connect(self.advance, Qt.QueuedConnection)
        presenter.activityChanged.connect(self.advance, Qt.QueuedConnection)
        signal = getattr(presenter.runtime, 'activityChanged', None)
        if signal is not None: signal.connect(self.advance, Qt.QueuedConnection)

    def start(self):
        """无额外确认开始已验签更新，进度窗口可取消。"""
        p = self.presenter
        if self.active or p.runtime._exiting or p.release is None or p.release.catalog is None:
            return
        if p._cancelled and p.active: return
        p._cancelled = False
        self.active = True
        self.dialog = TaskProgressDialog(
            '自动更新并压缩到桌面',
            '更新前会等其他任务结束，请先保存未保存的编辑内容。\n'
            '完成后自动重新打开原 WinBox；桌面的压缩包副本可以拷贝到主机使用。',
            p._owner(), show_immediately=False, cancel_text='取消',
            progress_formatter=lambda done, total: '正在下载并校验更新… ' + f'{min(100, round(done * 100 / total))}%')
        self.dialog.cancelRequested.connect(self._request_cancel)
        self.dialog.finished.connect(self._closed)
        self.dialog.open()
        self.advance()
        p.activityChanged.emit()

    def _closed(self, _result):
        self.dialog = None
        was_active, self.active = self.active, False
        if was_active: self.presenter.cancel_transfer()
        self.presenter.activityChanged.emit()

    def _request_cancel(self):
        """公共弹窗只请求取消，下载线程真正结束后再关闭。"""
        if not self.presenter._cancelled:
            self.presenter.cancel_transfer()

    def cancel(self):
        """等待所有者完成下载取消，无运行线程时立即回收。"""
        self.active = False
        if self.dialog is not None:
            if self.presenter._worker is not None:
                self.dialog.request_cancel()
            else:
                self.dialog.finish(True)

    def _fail(self, message):
        self.active = False
        self.dialog.finish(False, message)
        self.presenter.activityChanged.emit()

    def advance(self):
        """仅在签名下载完成且其他任务结束后启动安装。"""
        p = self.presenter
        if self.dialog is not None and self.dialog.cancelling:
            if p._worker is None:
                self.dialog.finish(True)
            return
        if not self.active or p.runtime._exiting: return
        if p._cancelled:
            self.cancel(); return
        if p.state == 'error':
            self._fail(p.error); return
        if p.plan and p.plan.get('conflicts'):
            self._fail('发现用户修改的文件，已停止自动更新。请在更新中心查看冲突。'); return
        if p.active:
            if p.state == 'downloading' and p.download_total:
                self.dialog.update_progress({'completed': p.download_completed, 'total': p.download_total})
            else:
                self.dialog.update_stage('正在下载并校验更新…' if p.state == 'downloading' else '正在检查更新文件…')
            return
        if p.state != 'ready':
            p.prepare_plan(download=True); return
        blockers = p.runtime.idle_blockers(include_app_update=False)
        if blockers:
            self.dialog.update_stage('更新已下载，等待其他任务结束：' + '；'.join(blockers))
            return
        try:
            from modules.platform_services.app_update_install import launch_helper
            from modules.platform_services.windows_user_paths import current_user_desktop
            from modules.ui_scale_manager import UiScaleManager
            desktop = current_user_desktop()
            if not desktop.is_dir(): raise FileNotFoundError('无法访问桌面：' + str(desktop))
            launch_helper(BASE_DIR, p.plan['stage'], appearance={
                'theme': p.runtime.config.get('ui', 'theme', fallback='dark.qss'),
                'scale': UiScaleManager.for_widget(self.dialog).global_scale}, desktop_archive=str(desktop))
        except Exception as exc:
            p.error = str(exc); self._fail('无法开始安装：' + str(exc)); return
        self.active = False
        self.dialog.finish(True)
        p.runtime.exit_application()

    def show_completion(self):
        """重启后读取本安装的有界结果，提供已存在 ZIP 的定位按钮。"""
        if self._completion_checked: return False
        if '--update-result' not in sys.argv:
            self._completion_checked = True
            return False
        from PySide6.QtWidgets import QApplication
        if self.presenter._owner() is None or QApplication.activeModalWidget() is not None: return True
        self._completion_checked = True
        try:
            identity = sys.argv[sys.argv.index('--update-result') + 1]
            if not re.fullmatch('[a-f0-9]{64}', identity): raise ValueError('Invalid update result identity')
            path = BASE_DIR / '.winbox-update' / identity / 'result.json'
            if path.stat().st_size > 32768: raise ValueError('Update result is too large')
            result = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(result, dict): raise ValueError('Invalid update result')
            for key in ('archive_path', 'archive_error', 'error'):
                value = result.get(key, '')
                if not isinstance(value, str) or '\x00' in value: raise ValueError('Invalid update result field')
        except (OSError, ValueError, IndexError) as exc:
            self.presenter._message('无法读取压缩结果：' + str(exc)); return True
        from .update_archive_result import show_archive_result
        show_archive_result(self.presenter, result)
        return True
