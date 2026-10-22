"""软件设置自动保存：独立提交全局、代理和下载配置。"""
import copy
from contextlib import contextmanager, nullcontext
from functools import wraps

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QAbstractSpinBox, QCheckBox, QComboBox, QKeySequenceEdit, QLineEdit


def suspend_software_autosave(method):
    """回显或取消其他配置时暂停信号保存，避免将中间状态写盘。"""
    @wraps(method)
    def wrapped(window, *args, **kwargs):
        controller = getattr(window, '_software_autosave', None)
        with controller.suspended() if controller else nullcontext():
            return method(window, *args, **kwargs)
    return wrapped


class SoftwareSettingsAutosave:
    """连接三页用户编辑信号，保存后只更新对应配置域的取消基线。"""

    def __init__(self, window):
        self.window = window
        self._depth = 0
        self._pending = set()
        self._errors = {}
        for index, domain in enumerate(('global', 'proxy', 'download')):
            self._connect_page(window.pages.widget(index), domain)

    @contextmanager
    def suspended(self):
        """支持嵌套回显，结束后恢复用户编辑保存。"""
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1

    def _connect_page(self, page, domain):
        """选择立即保存；文本在输入完成时保存，不在逐字输入时写盘。"""
        commit = lambda *_: self.save(domain)
        pending = lambda *_: self._mark_pending(domain)
        for widget in page.findChildren(QCheckBox):
            widget.toggled.connect(commit)
        for widget in page.findChildren(QComboBox):
            widget.currentIndexChanged.connect(commit)
        for widget in page.findChildren(QAbstractSpinBox):
            widget.setKeyboardTracking(False)
            widget.valueChanged.connect(commit)
            widget.lineEdit().textEdited.connect(pending)
        for widget in page.findChildren(QKeySequenceEdit):
            widget.keySequenceChanged.connect(pending)
            widget.editingFinished.connect(commit)
        for widget in page.findChildren(QLineEdit):
            if isinstance(widget.parentWidget(), (QAbstractSpinBox, QKeySequenceEdit, QComboBox)):
                continue
            widget.textEdited.connect(pending)
            widget.editingFinished.connect(commit)

    def _mark_pending(self, domain):
        if not self._depth:
            self._pending.add(domain)

    def save(self, domain, imported=False):
        """校验并提交一个配置域；失败时保留原配置并显示原因。"""
        if self._depth:
            return False
        self._pending.add(domain)
        try:
            with self.suspended():
                getattr(self, '_save_' + domain)(imported=imported)
        except (OSError, ValueError) as error:
            self._errors[domain] = str(error)
            self._show_errors()
            return False
        self._pending.discard(domain)
        self._errors.pop(domain, None)
        self._show_errors()
        self.window._settings_source_signature = self.window._current_settings_source_signature()
        return True

    def _show_errors(self):
        label = self.window.autosave_status_label
        label.setText('\n'.join(self._errors.values()))
        label.setVisible(bool(self._errors))

    def flush(self):
        """离开页面或关闭前提交尚未失去焦点的文本。"""
        for domain in tuple(self._pending):
            self.save(domain)

    def discard_pending(self):
        """关闭时清理未通过校验的编辑标记，保留已保存配置。"""
        self._pending.clear()
        self._errors.clear()
        self._show_errors()

    def _save_global(self, imported=False):
        w = self.window
        sequence = w.launcher_hotkey_edit.keySequence()
        enabled = w.launcher_hotkey_enabled.isChecked()
        if enabled and (sequence.count() != 1 or sequence[0] == 0):
            raise ValueError('快捷键未保存：请输入一组非空组合键，例如 Alt+Shift+F。')
        current = w.config_manager.load()
        updated = copy.deepcopy(w.config if imported else current)
        updated['ui'].update({
            'theme': w.theme_combo.currentText(),
            'scale': str(w._appearance_ctrl.current_scale()),
            'font': w._appearance_ctrl.current_font_family(),
            'font_size': str(w._appearance_ctrl.current_font_size()),
        })
        if enabled:
            updated['launcher']['hotkey'] = sequence.toString(QKeySequence.PortableText)
        updated['launcher'].update({
            'hotkey_enabled': str(enabled).lower(),
            'resident_enabled': str(w.launcher_resident_enabled.isChecked()).lower(),
        })
        updated['runtime'].update({
            'run_at_login': str(w.run_at_login_enabled.isChecked()).lower(),
            'auto_optimize_memory': str(w.auto_optimize_memory_enabled.isChecked()).lower(),
            'close_button_action': str(w.close_button_action_combo.currentData() or 'tray'),
        })
        # 只合并用户改过的字段，保留后台或其他页面刚写入的配置。
        edits = {}
        baseline = w._edit_snapshot['config']
        for section in ('ui', 'launcher', 'runtime'):
            edits[section] = {key: value for key, value in updated[section].items()
                              if value != baseline[section].get(key)}
            if not imported:
                updated[section] = dict(current[section])
                updated[section].update(edits[section])
        changed = updated != current
        hotkey_changed = any(updated['launcher'].get(key) != current['launcher'].get(key)
                             for key in ('hotkey', 'hotkey_enabled'))
        runtime_changed = updated['runtime'] != current['runtime']
        if changed:
            w.config_manager.save(updated)
        if imported:
            w.config = copy.deepcopy(updated)
            w._edit_snapshot['config'] = copy.deepcopy(updated)
        else:
            for section, values in edits.items():
                w.config[section].update(values)
                w._edit_snapshot['config'][section].update(values)
        w.original_theme_name = w.config['ui']['theme']
        w.original_ui_scale = int(w.config['ui']['scale'])
        w.original_font = w.config['ui']['font']
        w.original_font_size = int(w.config['ui']['font_size'])
        if hotkey_changed:
            w.launcherHotkeyChanged.emit(updated['launcher']['hotkey'])
        if runtime_changed or updated['launcher'] != current['launcher']:
            w.runtimeSettingsChanged.emit()

    def _save_download(self, imported=False):
        w = self.window
        if not hasattr(w, 'download_dir_input'):
            if imported:
                current = w.download_config_manager.load()
                if w.download_config != current:
                    w.download_config_manager.save(w.download_config)
                    w.downloadConfigChanged.emit()
                w._edit_snapshot['download_config'] = copy.deepcopy(w.download_config)
            return
        for widget in w.pages.widget(2).findChildren(QAbstractSpinBox):
            widget.interpretText()
        current = w.download_config_manager.load()
        if not imported:
            w.download_config = copy.deepcopy(current)
        w._save_download_values(persist=False)
        baseline = w._edit_snapshot['download_config']
        edits = {section: {key: value for key, value in w.download_config[section].items()
                           if value != (dict(baseline[section]) if baseline.has_section(section) else {}).get(key)}
                 for section in w.download_config.sections()}
        updated = copy.deepcopy(w.download_config if imported else current)
        for section, values in edits.items():
            if not updated.has_section(section):
                updated.add_section(section)
            updated[section].update(values)
        changed = updated != current
        if changed:
            w.download_config_manager.save(updated)
        if imported:
            w._edit_snapshot['download_config'] = copy.deepcopy(updated)
        else:
            for section, values in edits.items():
                if not baseline.has_section(section):
                    baseline.add_section(section)
                baseline[section].update(values)
        if changed:
            w.downloadConfigChanged.emit()

    def _save_proxy(self, imported=False):
        w = self.window
        if imported and not hasattr(w, '_proxy_save_fn'):
            w.proxy_config_manager.save()
            w.proxyConfigChanged.emit()
            return
        if hasattr(w, '_proxy_save_fn') and w._proxy_save_fn():
            w.proxyConfigChanged.emit()
