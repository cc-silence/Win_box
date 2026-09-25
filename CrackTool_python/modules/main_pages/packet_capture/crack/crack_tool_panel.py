"""跑包工作页右侧操作栏：导入、开始、暂停、取消、清空、跑完动作与结果入口。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from modules.common_widgets.combo_box import CommonComboBox

from modules.main_pages.page_action_buttons import create_page_text_button
from modules.crack_services.hashcat_runner import HashcatRunner
from .dictionary_preset_widgets import DictionaryPresetCombo


_AFTER_ACTIONS = ("none", "sleep", "hibernate", "shutdown")
_AFTER_LABELS = ("无操作", "睡眠", "休眠", "关机")


class CrackToolPanel(QWidget):
    """跑包快速操作栏；只发 actionRequested，不直接操作服务。

    动作：import 导入握手包，start 开始跑包，pause/resume 暂停与继续，
    stop 取消，clear 清空未开始，open_output_dir 打开结果目录。
    跑完动作下拉只收集选择，由服务在队列自然跑完后执行，取消不执行。
    """

    actionRequested = Signal(str)
    settingsChanged = Signal()

    def __init__(self, settings=None, parent=None):
        super().__init__(parent)
        self.setObjectName("captureToolPanel")
        self.setFocusPolicy(Qt.StrongFocus)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        task_group, task_layout = self._group("跑包任务")
        self.import_button = self._button(task_group, "导入握手包", "import")
        self.import_folder_button = self._button(task_group, "导入文件夹", "import_folder")
        self.import_folder_button.setToolTip("一次导入文件夹和子文件夹中的包，并放进同一个分组；不修改原文件。")
        self.import_button.setToolTip("选择已抓到的包，软件会检查并自动转换。支持 cap、pcap、pcapng、22000、hccapx，可一次选多个。")
        self.start_button = self._button(task_group, "开始跑包", "start")
        self.start_button.setToolTip("先勾选要跑的信号和字典预设，再点击开始。按预设及字典的排列顺序尝试，已试完的字典自动跳过；未找到密码时可换其他字典继续。")
        self.pause_button = self._button(task_group, "暂停", "pause")
        self.pause_button.setToolTip("暂时停止运算，再点一次继续。" if HashcatRunner.SUPPORTS_PAUSE else "当前方式不支持暂停，可点“取消”停止。下次能否接着跑，取决于是否已保存可恢复的进度。")
        self.stop_button = self._button(task_group, "取消", "stop")
        self.stop_button.setToolTip("停止当前任务并等待保存、清理完成。下次可从已保存的有效进度继续；直接强关程序可能丢失最近进度。")
        for button in (self.import_button, self.import_folder_button, self.start_button):
            task_layout.addWidget(button)
        pause_stop_row = QHBoxLayout()
        pause_stop_row.setSpacing(7)
        pause_stop_row.addWidget(self.pause_button, 1)
        pause_stop_row.addWidget(self.stop_button, 1)
        task_layout.addLayout(pause_stop_row)
        root.addWidget(task_group)

        preset_group, preset_layout = self._group("字典预设")
        self.preset_combo = DictionaryPresetCombo(preset_group)
        self.preset_combo.setToolTip("在这里勾选本次要用的字典预设，可以多选。字典设置页的标签只用于编辑，不代表会使用；运行中修改这里的选择，只影响下次启动。")
        self._preset_ids = []
        self._selected_presets = set()
        self._preset_names = {}
        self.preset_combo.selectionChanged.connect(self._presets_changed)
        preset_layout.addWidget(self.preset_combo)
        root.addWidget(preset_group)
        cleanup_group, cleanup_layout = self._group("信号清理")
        self.reset_button = self._button(cleanup_group, "清除已跑完信号状态", "reset_exhausted")
        self.reset_button.setToolTip("让已跑完的信号回到待跑状态，方便换字典继续。已试完的字典记录仍保留，不会自动从头重跑，也不会删除已有密码。")
        self.remove_cracked_button = self._button(cleanup_group, "移除所有已跑出信号", "remove_cracked")
        self.remove_cracked_button.setToolTip("确认后从名单移除已跑出密码的信号；原始包和结果文件保留。")
        self.remove_exhausted_button = self._button(cleanup_group, "移除所有已跑完信号", "remove_exhausted")
        self.remove_exhausted_button.setToolTip("确认后从名单移除已跑完但未找到密码的信号；原始包和结果文件保留。")
        for button in (self.reset_button, self.remove_cracked_button, self.remove_exhausted_button):
            cleanup_layout.addWidget(button)
        root.addWidget(cleanup_group)

        after_group, after_layout = self._group("跑包完成后")
        self.after_combo = CommonComboBox(after_group)
        self.after_combo.setObjectName("captureComboBox")
        self.after_combo.addItems(_AFTER_LABELS)
        self.after_combo.setToolTip(
            "默认选“无操作”。需要无人值守时，可选完成后睡眠、休眠或关机，请先保存其他工作。"
            "全部正常结束并保存结果后，会倒计时 30 秒，期间可取消；任务失败或被取消时不执行。")
        after_row = QHBoxLayout()
        after_row.setSpacing(6)
        after_row.addWidget(self._field_label("完成后动作", after_group))
        after_row.addWidget(self.after_combo, 1)
        after_layout.addLayout(after_row)
        root.addWidget(after_group)

        self.open_dir_button = self._button(after_group, "打开结果目录", "open_output_dir")
        self.open_dir_button.setProperty("tallAction", True)
        self.open_dir_button.setToolTip("打开跑包结果目录；跑出密码后按钮变绿。")
        after_layout.addWidget(self.open_dir_button)
        root.addStretch(1)

        self.load_settings(settings)
        self.after_combo.currentIndexChanged.connect(lambda _index: self.settingsChanged.emit())

    def load_settings(self, settings):
        """回显跑完动作。"""

        data = settings if isinstance(settings, dict) else {}
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        presets = CaptureSettingsManager.normalize_dictionary_presets(data)
        self._selected_presets = set(presets["selected_dictionary_presets"])
        self._preset_ids = [p["id"] for p in presets["dictionary_presets"]]
        self.sync_presets(presets["dictionary_presets"])
        action = str(data.get("after_action", "none") or "none")
        self.after_combo.setCurrentIndex(
            _AFTER_ACTIONS.index(action) if action in _AFTER_ACTIONS else 0)

    def collect_settings(self):
        """返回跑完动作选择。"""

        index = max(0, self.after_combo.currentIndex())
        return {"after_action": _AFTER_ACTIONS[min(index, len(_AFTER_ACTIONS) - 1)],
                "selected_dictionary_presets": [identity for identity in self._preset_ids if identity in self._selected_presets]}

    def sync_presets(self, presets):
        """同步名称与顺序，新建预设默认加入运行选择，保留已有空选择。"""
        ids = [p["id"] for p in presets]
        self._selected_presets.update(set(ids) - set(self._preset_ids))
        self._selected_presets.intersection_update(ids)
        self._preset_ids = ids
        self._preset_names = {p["id"]: p["name"] for p in presets}
        self.preset_combo.set_presets(presets, self._selected_presets)

    def _presets_changed(self, identities):
        """多选变更保存一次；完成后动作仍使用独立下拉。"""
        self._selected_presets = set(identities)
        self.settingsChanged.emit()

    def _button(self, parent, text, action):
        # 高度统一由跑包页 QSS 专属规则控制（路由器页的 20px 紧凑规则不适用这里），
        # 代码不再定死高度，避免 QSS max-height 与定高打架。
        button = create_page_text_button(self, text, text)
        button.setProperty("captureAction", action)
        button.clicked.connect(
            lambda _checked=False, control=button: self.actionRequested.emit(
                str(control.property("captureAction"))
            )
        )
        return button

    def _group(self, title):
        group = QGroupBox(title, self)
        group.setObjectName("captureToolGroup")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(6, 12, 6, 8)
        layout.setSpacing(7)
        return group, layout

    @staticmethod
    def _field_label(text, parent):
        label = QLabel(text, parent)
        label.setObjectName("captureToolFieldLabel")
        return label

    def set_state(self, task_state, paused=False, has_targets=False, has_result=False):
        """按任务状态切换按钮：空闲可导入/开始/清空；运行中可暂停/取消。

        参数 task_state 是 CrackTaskState 字符串；paused 表示已暂停（按钮切
        为继续）；has_targets 控制开始/清空可用；has_result 控制结果入口置绿。
        """

        busy = task_state in {"starting", "running", "paused", "stopping"}
        self._set_enabled(self.import_button, not busy)
        self._set_enabled(self.import_folder_button, not busy)
        self._set_enabled(self.reset_button, not busy and has_targets)
        self._set_enabled(self.remove_cracked_button, not busy and has_targets)
        self._set_enabled(self.remove_exhausted_button, not busy and has_targets)
        self._set_enabled(self.start_button, not busy and has_targets)
        self.start_button.setText("跑包中……" if busy else "开始跑包")
        self.pause_button.setText("继续" if paused else "暂停")
        self.pause_button.setProperty("captureAction", "resume" if paused else "pause")
        self._set_enabled(self.pause_button, HashcatRunner.SUPPORTS_PAUSE and busy and task_state not in {"stopping", "starting"})
        self.stop_button.setText("正在停止…" if task_state == "stopping" else "取消")
        self._set_enabled(self.stop_button, busy and task_state != "stopping")
        self._sync_running_visual(self.start_button, busy and not paused)
        if bool(self.open_dir_button.property("hasCaptureResult")) != bool(has_result):
            self.open_dir_button.setProperty("hasCaptureResult", bool(has_result))
            self.open_dir_button.style().unpolish(self.open_dir_button)
            self.open_dir_button.style().polish(self.open_dir_button)
            self.open_dir_button.update()

    def _set_enabled(self, button, enabled):
        enabled = bool(enabled)
        if button.isEnabled() and not enabled and button.hasFocus():
            self.setFocus(Qt.OtherFocusReason)
        button.setEnabled(enabled)

    @staticmethod
    def _sync_running_visual(button, running):
        running = bool(running)
        if bool(button.property("guided")) != running:
            button.set_guided_mode(running)


__all__ = ["CrackToolPanel"]
