# ///////////////////////////////////////////////////////////////
#
# 作者：WANDERSON M.PIMENTA
# 项目使用 Qt Designer 和 PySide6 制作
# V: 1.0.0
#
# 只要在 Python 脚本中保留相应署名，本项目可自由用于任何用途。
# 可视化界面（GUI）中的任何信息都可以修改，
# 不会产生额外限制。
#
# 如果要将产品用于商业用途，需要注意 Qt 许可证限制，
# 建议到官方网站阅读相关说明：
# https://doc.qt.io/qtforpython/licenses.html
#
# ///////////////////////////////////////////////////////////////

# 主文件
# ///////////////////////////////////////////////////////////////
from PySide6.QtCore import QEasingCurve, QEvent, QParallelAnimationGroup, QPropertyAnimation, QTimer, Qt
from PySide6.QtWidgets import QPushButton, QSizeGrip

from modules.app_settings import Settings
from modules.icon_utils import get_theme_icon
from modules.app_settings import is_light_theme
from modules.widgets import CustomGrip

# 全局变量
# ///////////////////////////////////////////////////////////////
GLOBAL_STATE = False
GLOBAL_TITLE_BAR = True

class UIFunctions:
    # 最大化/还原
    # ///////////////////////////////////////////////////////////////
    def maximize_restore(self):
        global GLOBAL_STATE
        status = GLOBAL_STATE
        is_light = is_light_theme(self.current_theme_name)
        if status == False:
            self.showMaximized()
            GLOBAL_STATE = True
            self.ui.appMargins.setContentsMargins(0, 0, 0, 0)
            self.ui.maximizeRestoreAppBtn.setToolTip("")
            self.ui.maximizeRestoreAppBtn.setIcon(get_theme_icon(u":/icons/images/icons/icon_restore.png", is_light))
            self.ui.frame_size_grip.hide()
            self.left_grip.hide()
            self.right_grip.hide()
            self.top_grip.hide()
            self.bottom_grip.hide()
        else:
            GLOBAL_STATE = False
            self.showNormal()
            self.resize(self.width()+1, self.height()+1)
            # 主窗口不再使用外发光阴影，外边距保持 0，避免透明窗口边缘露出黑边。
            self.ui.appMargins.setContentsMargins(0, 0, 0, 0)
            self.ui.maximizeRestoreAppBtn.setToolTip("")
            self.ui.maximizeRestoreAppBtn.setIcon(get_theme_icon(u":/icons/images/icons/icon_maximize.png", is_light))
            self.ui.frame_size_grip.show()
            self.left_grip.show()
            self.right_grip.show()
            self.top_grip.show()
            self.bottom_grip.show()

    # 返回状态
    # ///////////////////////////////////////////////////////////////
    def returStatus(self):
        return GLOBAL_STATE

    # 设置状态
    # ///////////////////////////////////////////////////////////////
    def setStatus(self, status):
        global GLOBAL_STATE
        GLOBAL_STATE = status

    # 切换菜单
    # ///////////////////////////////////////////////////////////////
    def toggleMenu(self, enable):
        if enable:
            # 获取宽度
            width = self.ui.leftMenuBg.width()
            maxExtend = Settings.MENU_WIDTH
            standard = 60

            # 设置最大宽度
            if width == 60:
                widthExtended = maxExtend
            else:
                widthExtended = standard
            expanding = width == standard

            quick_settings_page = getattr(self, "quick_settings_page", None)
            if quick_settings_page is not None and quick_settings_page.isVisible():
                quick_settings_page.set_sidebar_resizing(True)

            # 折叠时立即隐藏文字，图标由 QPushButton.setIcon() 居中绘制。
            # 展开文字等宽度动画结束后恢复，避免动画过程出现文字重叠或裁切。
            sidebar_btn_names = [
                "btn_software_download", "btn_software_update", "btn_new",
                "quickCommandBtn", "settingBtn",
            ]
            if width != 60:  # 当前展开 → 即将折叠
                for name in sidebar_btn_names:
                    btn = getattr(self.ui, name, None)
                    if btn is not None:
                        if not btn.property("_menuText"):
                            btn.setProperty("_hiddenText", btn.text())
                        btn.setText("")
                compact_handler = getattr(self, "_set_sidebar_compact", None)
                if callable(compact_handler):
                    compact_handler(True)

            # 动画
            self.animation = QPropertyAnimation(self.ui.leftMenuBg, b"minimumWidth")
            self.animation.setDuration(Settings.TIME_ANIMATION)
            self.animation.setStartValue(width)
            self.animation.setEndValue(widthExtended)
            self.animation.setEasingCurve(QEasingCurve.InOutQuart)
            finished_handler = getattr(self, "_on_sidebar_animation_finished", None)
            if callable(finished_handler):
                self.animation.finished.connect(lambda: finished_handler(expanding))
            self.animation.start()

    # 切换右侧扩展面板
    # ///////////////////////////////////////////////////////////////
    def toggleRightBox(self, enable):
        if enable:
            # 获取宽度
            width = self.ui.extraRightBox.width()
            maxExtend = Settings.RIGHT_BOX_WIDTH
            color = Settings.BTN_RIGHT_BOX_COLOR
            standard = 0

            # 获取按钮样式
            style = self.ui.settingsTopBtn.styleSheet()

            # 设置最大宽度
            if width == 0:
                widthExtended = maxExtend
                # 选中按钮
                self.ui.settingsTopBtn.setStyleSheet(style + color)
            else:
                widthExtended = standard
                # 重置按钮
                self.ui.settingsTopBtn.setStyleSheet(style.replace(color, ''))

            UIFunctions.start_box_animation(self, 0, width, "right")

    def start_box_animation(self, left_box_width, right_box_width, direction):
        right_width = 0
        left_width = 0 

        # 检查数值
        if left_box_width == 0 and direction == "left":
            left_width = 240
        else:
            left_width = 0
        # 检查数值
        if right_box_width == 0 and direction == "right":
            right_width = 240
        else:
            right_width = 0       

        # 右侧扩展面板动画        
        self.right_box = QPropertyAnimation(self.ui.extraRightBox, b"minimumWidth")
        self.right_box.setDuration(Settings.TIME_ANIMATION)
        self.right_box.setStartValue(right_box_width)
        self.right_box.setEndValue(right_width)
        self.right_box.setEasingCurve(QEasingCurve.InOutQuart)

        # 组合动画
        self.group = QParallelAnimationGroup()
        self.group.addAnimation(self.right_box)
        self.group.start()

    # 切换 QStackedWidget 页面
    # ///////////////////////////////////////////////////////////////
    @staticmethod
    def fade_switch_stack(stacked_widget, target_widget, duration=200):
        stacked_widget.setCurrentWidget(target_widget)

    # 选中/取消选中菜单
    # ///////////////////////////////////////////////////////////////
    # 选中
    def selectMenu(getStyle):
        select = getStyle + Settings.MENU_SELECTED_STYLESHEET
        return select

    # 取消选中
    def deselectMenu(getStyle):
        deselect = getStyle.replace(Settings.MENU_SELECTED_STYLESHEET, "")
        return deselect

    # 开始选中
    def selectStandardMenu(self, widget):
        for w in self.ui.topMenu.findChildren(QPushButton):
            if w.objectName() == widget:
                w.setStyleSheet(UIFunctions.selectMenu(w.styleSheet()))

    # 重置选中状态
    def resetStyle(self, widget):
        for w in self.ui.topMenu.findChildren(QPushButton):
            if w.objectName() != widget:
                w.setStyleSheet(UIFunctions.deselectMenu(w.styleSheet()))

    # 导入 QSS/CSS 主题文件
    # ///////////////////////////////////////////////////////////////
    def theme(self, file, useCustomTheme):
        if useCustomTheme:
            str = open(file, 'r', encoding="utf-8").read()
            self.ui.styleSheet.setStyleSheet(str)

    # 开始 - 界面定义
    # ///////////////////////////////////////////////////////////////
    def uiDefinitions(self):
        def dobleClickMaximizeRestore(event):
            # 双击时切换状态
            if event.type() == QEvent.MouseButtonDblClick:
                QTimer.singleShot(250, lambda: UIFunctions.maximize_restore(self))
        self.ui.titleRightInfo.mouseDoubleClickEvent = dobleClickMaximizeRestore

        if Settings.ENABLE_CUSTOM_TITLE_BAR:
            # 标准标题栏
            self.setWindowFlags(Qt.FramelessWindowHint)
            self.setAttribute(Qt.WA_TranslucentBackground)
            # ui_main.py 生成文件默认给阴影预留 10px 透明边距；主窗口去阴影后必须运行时归零。
            self.ui.appMargins.setContentsMargins(0, 0, 0, 0)

            # 移动窗口/最大化/还原
            def moveWindow(event):
                # 如果已最大化则还原为普通窗口
                if UIFunctions.returStatus(self):
                    UIFunctions.maximize_restore(self)
                # 移动窗口
                if event.buttons() == Qt.LeftButton:
                    target_pos = self.pos() + event.globalPos() - self.dragPos
                    if target_pos == self.pos():
                        event.accept()
                        return
                    self.move(target_pos)
                    self.dragPos = event.globalPos()
                    event.accept()
            def beginMoveWindow(event):
                if event.button() == Qt.LeftButton:
                    self.dragPos = event.globalPos()
                    event.accept()
            self.ui.titleRightInfo.mousePressEvent = beginMoveWindow
            self.ui.titleRightInfo.mouseMoveEvent = moveWindow

            # 自定义缩放拖拽区域
            self.left_grip = CustomGrip(self, Qt.LeftEdge, True)
            self.right_grip = CustomGrip(self, Qt.RightEdge, True)
            self.top_grip = CustomGrip(self, Qt.TopEdge, True)
            self.bottom_grip = CustomGrip(self, Qt.BottomEdge, True)

        else:
            self.ui.appMargins.setContentsMargins(0, 0, 0, 0)
            self.ui.minimizeAppBtn.hide()
            self.ui.maximizeRestoreAppBtn.hide()
            self.ui.closeAppBtn.hide()
            self.ui.frame_size_grip.hide()

        # 主窗口阴影会在透明无边框窗口边缘形成黑边，尤其侧栏折叠时更明显；这里显式关闭。
        self.ui.bgApp.setGraphicsEffect(None)

        # 调整窗口大小
        self.sizegrip = QSizeGrip(self.ui.frame_size_grip)
        self.sizegrip.setStyleSheet("width: 20px; height: 20px; margin 0px; padding: 0px;")

        # 常驻运行时下最小化应隐藏到托盘，才能触发空闲页面释放；无运行时时保留系统最小化。
        minimize_handler = getattr(self, "minimize_to_tray", None)
        self.ui.minimizeAppBtn.clicked.connect(
            minimize_handler if callable(minimize_handler) else self.showMinimized
        )

        # 最大化/还原
        self.ui.maximizeRestoreAppBtn.clicked.connect(lambda: UIFunctions.maximize_restore(self))

        # 关闭应用
        self.ui.closeAppBtn.clicked.connect(lambda: self.close())

    def resize_grips(self):
        if Settings.ENABLE_CUSTOM_TITLE_BAR:
            self.left_grip.setGeometry(0, 10, 10, self.height())
            self.right_grip.setGeometry(self.width() - 10, 10, 10, self.height())
            self.top_grip.setGeometry(0, 0, self.width(), 10)
            self.bottom_grip.setGeometry(0, self.height() - 10, self.width(), 10)

    # ///////////////////////////////////////////////////////////////
    # 结束 - 界面定义
