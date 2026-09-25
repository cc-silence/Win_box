"""主窗口首次打开的尺寸策略；使用 Qt 逻辑坐标，不重复乘系统 DPI。"""

from PySide6.QtCore import QRect, QSize


def initial_window_geometry(screen_rect, available_rect, minimum_size):
    """按屏幕宽高的三分之二计算窗口，并在工作区居中。

    参数均为 Qt 逻辑坐标；1920×1080 对应 1280×720。
    最小操作尺寸优先于占屏比例，工作区边界优先于最小尺寸。
    返回 QRect；只计算尺寸，不读写配置或改变窗口状态。
    """
    if not screen_rect.isValid() or not available_rect.isValid():
        raise ValueError("计算初始窗口大小需要有效的屏幕和可用区域")
    preferred = QSize(round(screen_rect.width() * 2 / 3),
                      round(screen_rect.height() * 2 / 3))
    size = preferred.expandedTo(minimum_size).boundedTo(available_rect.size())
    left = available_rect.x() + (available_rect.width() - size.width()) // 2
    top = available_rect.y() + (available_rect.height() - size.height()) // 2
    return QRect(left, top, size.width(), size.height())


def apply_initial_window_geometry(window):
    """仅在主窗口构建结束、首次 show 之前调用；不注册事件或覆盖后续用户尺寸。"""
    screen = window.screen()
    if screen is None:
        # 无可用屏幕时保留原有启动基准，后续交由窗口系统处理。
        window.resize(1280, 720)
        return
    window.ensurePolished()
    if window.layout() is not None:
        window.layout().activate()
    available = screen.availableGeometry()
    minimum = window.minimumSize().expandedTo(window.minimumSizeHint())
    geometry = initial_window_geometry(screen.geometry(), available, minimum)
    # 避免旧的显式最小尺寸将窗口强行撑出小屏幕/高 DPI 工作区。
    window.setMinimumSize(window.minimumSize().boundedTo(available.size()))
    window.setGeometry(geometry)


def scaled_window_geometry(previous, old_scale, new_scale, available, minimum):
    """Scale normal-window dimensions once and keep the result on its monitor."""
    if old_scale <= 0 or new_scale <= 0 or not available.isValid():
        raise ValueError("Window scaling requires positive scales and a valid work area")
    ratio = new_scale / old_scale
    preferred = QSize(round(previous.width() * ratio), round(previous.height() * ratio))
    desired = preferred.expandedTo(minimum)
    maximize = desired.width() > available.width() or desired.height() > available.height()
    size = desired.boundedTo(available.size())
    left = previous.x() + (previous.width() - size.width()) // 2
    top = previous.y() + (previous.height() - size.height()) // 2
    left = max(available.left(), min(left, available.right() - size.width() + 1))
    top = max(available.top(), min(top, available.bottom() - size.height() + 1))
    return QRect(left, top, size.width(), size.height()), maximize


def apply_scaled_window_geometry(window, previous, old_scale):
    """Preserve explicit maximization; only an actual scale change resizes a window."""
    new_scale = window.scale_manager.global_scale
    if new_scale == old_scale or window.isMaximized() or window.isFullScreen():
        return
    screen = window.screen()
    if screen is None:
        return
    window.ensurePolished()
    window.layout().activate()
    available = screen.availableGeometry()
    minimum = window.minimumSize().expandedTo(window.minimumSizeHint())
    geometry, maximize = scaled_window_geometry(previous, old_scale, new_scale, available, minimum)
    window.setMinimumSize(window.minimumSize().boundedTo(available.size()))
    if maximize:
        window.showMaximized()
    else:
        window.setGeometry(geometry)
    window.update_resize_grips()
