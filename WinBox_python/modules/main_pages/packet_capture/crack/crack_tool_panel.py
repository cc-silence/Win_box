"""跑包工作页右侧操作栏：导入、开始、暂停、取消、清空、跑完动作与结果入口。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QGroupBox, QLabel, QVBoxLayout, QWidget

from modules.main_pages.page_action_buttons import create_page_text_button
from modules.crack_services.hashcat_runner import HashcatRunner


_AFTER_ACTIONS = ("none", "sleep", "hibernate", "shutdown")
_AFTER_LABELS = ("无操作", "睡眠", "休眠", "关机（60 秒倒计时）")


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
        self.import_button.setToolTip("导入 cap/pcap/pcapng/22000/hccapx；cap 类先校验再转 22000。")
        self.start_button = self._button(task_group, "开始跑包", "start")
        self.start_button.setToolTip("按设置页的字典顺序逐个跑；跑完一个自动跑下一个。")
        self.pause_button = self._button(task_group, "暂停", "pause")
        self.pause_button.setToolTip("请求暂停/继续。" if HashcatRunner.SUPPORTS_PAUSE else "当前 Windows 后台启动方式不支持控制台暂停；可取消，是否可续跑以已有有效检查点为准。")
        self.stop_button = self._button(task_group, "取消", "stop")
        self.stop_button.setToolTip("停止当前任务；仅已有有效检查点可续跑，强制停止可能丢失最近进度。")
        for button in (self.import_button, self.start_button, self.pause_button, self.stop_button):
            task_layout.addWidget(button)
        root.addWidget(task_group)

        manage_group, manage_layout = self._group("目标管理")
        self.clear_button = self._button(manage_group, "清空未开始", "clear")
        self.clear_button.setToolTip("移除待跑/失败/已跑完的目标；正在跑的不动。")
        manage_layout.addWidget(self.clear_button)
        root.addWidget(manage_group)

        after_group, after_layout = self._group("跑包完成后")
        self.after_combo = QComboBox(after_group)
        self.after_combo.setObjectName("captureComboBox")
        self.after_combo.addItems(_AFTER_LABELS)
        self.after_combo.setToolTip(
            "队列彻底跑完（非取消）后执行：睡眠/休眠立即执行；关机给 60 秒倒计时，"
            "管理员终端执行 shutdown /a 可取消。结果文件先落盘再执行动作。")
        after_layout.addWidget(self._field_label("完成后动作", after_group))
        after_layout.addWidget(self.after_combo)
        root.addWidget(after_group)

        self.open_dir_button = self._button(self, "打开结果目录", "open_output_dir")
        self.open_dir_button.setProperty("tallAction", True)
        self.open_dir_button.setToolTip("打开跑包结果目录；跑出密码后按钮变绿。")
        root.addWidget(self.open_dir_button)
        root.addStretch(1)

        self.load_settings(settings)
        self.after_combo.currentIndexChanged.connect(lambda _index: self.settingsChanged.emit())

    def load_settings(self, settings):
        """回显跑完动作。"""

        data = settings if isinstance(settings, dict) else {}
        action = str(data.get("after_action", "none") or "none")
        self.after_combo.setCurrentIndex(
            _AFTER_ACTIONS.index(action) if action in _AFTER_ACTIONS else 0)

    def collect_settings(self):
        """返回跑完动作选择。"""

        index = max(0, self.after_combo.currentIndex())
        return {"after_action": _AFTER_ACTIONS[min(index, len(_AFTER_ACTIONS) - 1)]}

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
        self._set_enabled(self.clear_button, not busy and has_targets)
        self._set_enabled(self.start_button, not busy and has_targets)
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
