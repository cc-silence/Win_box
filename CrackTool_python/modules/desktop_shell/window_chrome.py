"""State-driven chrome and native title dragging for the standalone window."""
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtWidgets import QApplication

from modules.config_manager import BASE_DIR
from modules.icon_utils import get_theme_icon


class WindowChromeController(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._press = None
        self._offset = QPoint()
        self._dragging = False
        self._horizontal_anchor = 0.5
        self._normal_root_margins = window.root_layout._winbox_base_layout["margins"]
        window.installEventFilter(self)
        self._title_widgets = (window.title_bar, window.title_label)
        for widget in self._title_widgets:
            widget.installEventFilter(self)
        self.sync_state()

    def sync_state(self):
        window = self.window
        expanded = window.isMaximized() or window.isFullScreen()
        margins = (0, 0, 0, 0) if expanded else self._normal_root_margins
        window.scale_manager.bind_layout(window.root_layout, margins=margins, spacing=0)
        for frame in (window.window_frame, window.title_bar):
            if frame.property("windowExpanded") != expanded:
                frame.setProperty("windowExpanded", expanded)
                frame.style().unpolish(frame)
                frame.style().polish(frame)
                frame.update()
        name = "icon_restore.png" if expanded else "icon_maximize.png"
        path = str(BASE_DIR / "images/icons" / name)
        button = window.maximize_button
        button.setProperty("iconPath", path)
        button.setIcon(get_theme_icon(path, window.light_theme))
        button.setToolTip("还原" if expanded else "最大化")
        for grip in (*window._all_grips(), window.size_grip):
            grip.setVisible(not expanded)

    def toggle_maximized(self):
        window = self.window
        if window.isMaximized() or window.isFullScreen():
            window.showNormal()
        else:
            window.showMaximized()

    def _reset_drag(self):
        self._press = None
        self._dragging = False

    def _start_system_move(self):
        handle = self.window.windowHandle()
        return handle is not None and handle.startSystemMove()

    def _move(self, position):
        window = self.window
        if not self._dragging:
            if (position - self._press).manhattanLength() < QApplication.startDragDistance():
                return
            if window.isMaximized() or window.isFullScreen():
                title_y = self._offset.y()
                normal_geometry = window.normalGeometry()
                window.showNormal()
                if normal_geometry.isValid():
                    window.resize(normal_geometry.size())
                # Keep the same horizontal grab position when restoring a wide window.
                self._offset = QPoint(round(window.width() * self._horizontal_anchor),
                                      min(title_y, window.title_bar.geometry().bottom()))
                window.move(position - self._offset)
            self._dragging = True
            # Prefer the window manager's move loop for snapping and multi-monitor behavior.
            if self._start_system_move():
                self._reset_drag()
                return
        # Offscreen/unsupported platforms still get deterministic drag-to-restore.
        window.move(position - self._offset)

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.window:
            if kind in (QEvent.WindowStateChange, QEvent.Show):
                self.sync_state()
            return False
        if watched not in self._title_widgets:
            return False
        if kind == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            self._reset_drag()
            self.toggle_maximized()
            event.accept()
            return True
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press = event.globalPosition().toPoint()
            self._offset = self._press - self.window.frameGeometry().topLeft()
            self._horizontal_anchor = min(1.0, max(0.0, self._offset.x() / max(1, self.window.width())))
            self._dragging = False
            event.accept()
            return True
        if kind == QEvent.MouseMove and self._press is not None:
            if event.buttons() & Qt.LeftButton:
                self._move(event.globalPosition().toPoint())
            else:
                self._reset_drag()
            event.accept()
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            self._reset_drag()
            event.accept()
            return True
        return False
