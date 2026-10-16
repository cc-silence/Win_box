"""\u6807\u9898\u680f\u9690\u79c1\u6309\u94ae\uff0c\u590d\u7528\u73b0\u6709\u56fe\u6807\u548c\u7f29\u653e\u3002"""
from PySide6.QtCore import QObject, QSize, Qt, QSignalBlocker
from PySide6.QtWidgets import QPushButton
from modules.config_manager import BASE_DIR
from modules.icon_utils import get_theme_icon
from modules.dialog_theme import is_light_theme

class PrivacyTitleButton(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.button = QPushButton(window.ui.rightButtons)
        self.button.setObjectName('privacyToggleBtn')
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setCheckable(True)
        self.button.setAccessibleName('\u9690\u79c1\u6a21\u5f0f')
        window.ui.horizontalLayout_2.insertWidget(0, self.button)
        self.button.clicked.connect(window.display_privacy.set_enabled)
        window.display_privacy.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        window = self.window
        enabled = window.display_privacy.enabled
        scale = getattr(window, 'scale_manager', None)
        px = scale.px if scale else int
        self.button.setFixedSize(px(28), px(28))
        self.button.setIconSize(QSize(px(20), px(20)))
        icon = 'cil-lock-locked.png' if enabled else 'cil-lock-unlocked.png'
        self.button.setIcon(get_theme_icon(str(BASE_DIR / 'images' / 'icons' / icon),
                            is_light_theme(getattr(window, 'current_theme_name', ''))))
        with QSignalBlocker(self.button):
            self.button.setChecked(enabled)
        self.button.setToolTip('\u5173\u95ed\u9690\u79c1\u6a21\u5f0f' if enabled else '\u5f00\u542f\u9690\u79c1\u6a21\u5f0f\uff08\u9690\u85cf\u7f51\u7edc\u6807\u8bc6\uff09')
