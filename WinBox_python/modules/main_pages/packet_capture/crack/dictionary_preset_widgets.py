"""字典预设标签与名称输入，复用页面按钮和公共弹窗主题。"""

from PySide6.QtCore import QEvent, Qt, Signal, QSignalBlocker
from PySide6.QtWidgets import (QStyle, QStyleOptionComboBox, QStylePainter,
                              QHBoxLayout, QLayout, QLineEdit, QScrollArea, QTabBar, QWidget)
from modules.common_widgets.combo_box import CommonComboBox
from modules.common_widgets.common_dialogs import apply_common_dialog_theme, _create_dialog_button
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.main_pages.page_action_buttons import create_page_icon_button
from modules.config_manager import BASE_DIR


class DictionaryPresetCombo(CommonComboBox):
    """使用原生下拉外观显示多选摘要；变更只发有序预设 ID。"""

    selectionChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("captureComboBox")
        self.view().setObjectName("dictionaryPresetPopup")
        self._summary = ""
        self.view().viewport().installEventFilter(self)
        self.view().installEventFilter(self)

    def set_presets(self, presets, selected):
        """同步名称、顺序和勾选，不把当前索引当作运行选择。"""
        selected = set(selected).intersection(p["id"] for p in presets)
        entries = [(None, "全部预设"), *((p["id"], p["name"]) for p in presets)]
        with QSignalBlocker(self):
            if [self.itemData(i) for i in range(self.count())] != [key for key, _ in entries]:
                self.clear()
                for key, name in entries:
                    self.addItem(name, key)
            for row, (key, name) in enumerate(entries):
                self.setItemText(row, name)
                # CheckStateRole 必须存 Qt 可绘制的整数，不能存 Python 枚举对象。
                state = (2 if presets and len(selected) == len(presets) else
                         1 if selected else 0) if key is None else (2 if key in selected else 0)
                self.setItemData(row, state, Qt.CheckStateRole)
            self._summary = f"已选 {len(selected)}/{len(presets)}"
            self.setAccessibleName(self._summary)
        self.update()

    def _toggle(self, index):
        if not index.isValid():
            return
        ids = [self.itemData(i) for i in range(1, self.count())]
        selected = {self.itemData(i) for i in range(1, self.count())
                    if Qt.CheckState(self.itemData(i, Qt.CheckStateRole)) == Qt.Checked}
        if index.row() == 0:
            selected = set() if len(selected) == len(ids) else set(ids)
        elif index.data(Qt.UserRole) in selected:
            selected.remove(index.data(Qt.UserRole))
        else:
            selected.add(index.data(Qt.UserRole))
        self.set_presets([{"id": self.itemData(i), "name": self.itemText(i)}
                          for i in range(1, self.count())], selected)
        self.selectionChanged.emit(tuple(key for key in ids if key in selected))

    def eventFilter(self, watched, event):
        if watched is self.view().viewport() and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            if event.button() == Qt.LeftButton:
                index = self.view().indexAt(event.position().toPoint())
                if index.isValid():
                    self.view().setCurrentIndex(index)
                    if event.type() == QEvent.MouseButtonRelease:
                        self._toggle(index)
                    return True
        if watched is self.view() and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Space:
            self._toggle(self.view().currentIndex())
            return True
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = self._summary
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)


class PresetNameDialog(FramelessDialog):
    """只返回非空名称，关闭或取消不修改预设。"""

    def __init__(self, name, parent=None):
        super().__init__("字典预设名称", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.edit = QLineEdit(name, self)
        self.edit.setObjectName("captureLineEdit")
        self.edit.setMaxLength(128)
        self.content_layout.addWidget(self.edit)
        accept = _create_dialog_button("确认", self, "settingsPrimaryButton")
        accept.setProperty("dialogAcceptButton", True)
        cancel = _create_dialog_button("取消", self, "settingsSecondaryButton")
        accept.setEnabled(bool(name.strip()))
        self.edit.textChanged.connect(lambda text: accept.setEnabled(bool(text.strip())))
        accept.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        self.button_layout.addWidget(accept)
        self.button_layout.setSpacing(8)
        self.button_layout.addWidget(cancel)

    def showEvent(self, event):
        """在真实显示时聚焦并全选，直接输入或 Enter 均走确认入口。"""
        super().showEvent(event)
        self.edit.setFocus(Qt.OtherFocusReason)
        self.edit.selectAll()


class _PresetTabBar(QTabBar):
    """完整保留标签宽度，由外层滚动区域处理溢出。"""

    def tabLayoutChange(self):
        width = sum(self.tabRect(index).width() for index in range(self.count()))
        if self.minimumWidth() != width:
            self.setMinimumWidth(width)


class DictionaryPresetTabs(QScrollArea):
    """标签和加号同处紧凑行，溢出时一起滚动，保证加号紧邻最后标签。"""

    addRequested = Signal()
    renameRequested = Signal(int)
    deleteRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidgetResizable(True)
        content = QWidget(self)
        row = QHBoxLayout(content)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        row.setSizeConstraint(QLayout.SetMinAndMaxSize)
        self.bar = _PresetTabBar(content)
        self.bar.setObjectName("dictionaryPresetTabs")
        self.bar.setExpanding(False)
        self.bar.setUsesScrollButtons(False)
        self.bar.setToolTip("预设是一组常用字典。点击标签编辑这组字典，实际使用哪些组请到跑包侧栏勾选。右键可改名或删除，不删除原字典；删除最后一组时会保留字典并恢复默认组。")
        self.bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.bar.customContextMenuRequested.connect(self._open_menu)
        self.plus = create_page_icon_button(content, str(BASE_DIR / "images" / "icons" / "list-add.svg"),
                                            "添加字典预设，默认勾选用于下次运行。")
        self.plus.setProperty("dictionaryPresetAdd", True)
        row.addWidget(self.bar)
        row.addWidget(self.plus)
        row.addStretch(1)
        self.setWidget(content)
        self.plus.clicked.connect(self.addRequested)
        self.bar.tabBarDoubleClicked.connect(self.renameRequested)
        content.installEventFilter(self)
        self.bar.currentChanged.connect(self._sync_geometry)
        self.horizontalScrollBar().rangeChanged.connect(self._sync_geometry)
        self._sync_geometry()

    def _open_menu(self, position):
        """按右击标签的稳定 ID 操作，空白及忙时不打开菜单。"""
        from modules.dialog_theme import create_themed_menu, detect_light_theme
        index = self.bar.tabAt(position)
        if index < 0 or not self.isEnabled():
            return
        identity = self.bar.tabData(index)
        menu = create_themed_menu(self, detect_light_theme(self))
        rename = menu.addAction("重命名预设")
        delete = menu.addAction("删除预设")
        try:
            chosen = menu.exec(self.bar.mapToGlobal(position))
            if chosen is None or not self.isEnabled():
                return
            index = next((i for i in range(self.bar.count())
                          if self.bar.tabData(i) == identity), -1)
            if index < 0:
                return
            if chosen == rename:
                self.renameRequested.emit(index)
            elif chosen == delete:
                self.deleteRequested.emit(identity)
        finally:
            menu.deleteLater()

    def _sync_geometry(self, *_args):
        """按内容高度布局；溢出时滚到当前标签，末项同时露出加号。"""
        content = self.widget()
        side = max(28, self.bar.sizeHint().height())
        if self.plus.width() != side or self.plus.height() != side:
            self.plus.setFixedSize(side, side)
        content.layout().activate()
        height = content.layout().sizeHint().height()
        if content.minimumWidth() > self.viewport().width():
            height += self.horizontalScrollBar().sizeHint().height()
        if self.height() != height:
            self.setFixedHeight(height)
        index = self.bar.currentIndex()
        if index == self.bar.count() - 1:
            self.ensureWidgetVisible(self.plus, 0, 0)
        elif index >= 0:
            rect = self.bar.tabRect(index)
            self.ensureVisible(self.bar.x() + rect.center().x(), 0, rect.width() // 2, 0)

    def eventFilter(self, watched, event):
        if watched is self.widget() and event.type() in (QEvent.LayoutRequest, QEvent.Resize):
            self._sync_geometry()
        return super().eventFilter(watched, event)
