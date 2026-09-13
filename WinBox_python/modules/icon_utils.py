# 图标颜色反转工具
# 亮色主题下将白色图标转为深灰色，暗色主题保持原样。
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QPointF
from PySide6.QtGui import QImage, QIcon, QPixmap, QPainter, QColor, QBrush, QPainterPath, QPen

# 缓存：{"light": {resource_path: QIcon}, "dark": {resource_path: QIcon}}
_icon_cache: dict[str, dict[str, QIcon]] = {}


def _create_color_icon(resource_path: str, color: QColor) -> QIcon:
    """将白色图标的所有非透明像素替换为目标颜色，返回 QIcon。"""
    img = QImage(resource_path)
    if img.isNull():
        return QIcon(resource_path)

    result = QImage(img.size(), QImage.Format_ARGB32)
    result.fill(Qt.transparent)

    painter = QPainter(result)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.drawImage(0, 0, img)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(result.rect(), QBrush(color))
    painter.end()

    return QIcon(QPixmap.fromImage(result))


def get_theme_icon(
    resource_path: str,
    is_light: bool,
    light_color: QColor | None = None,
    dark_color: QColor | None = None,
) -> QIcon:
    """根据主题返回对应颜色的图标（带内存缓存）。

    - 暗色主题默认直接返回资源图标；传入 dark_color 时统一着色为高对比颜色。
    - 亮色主题返回深灰色版本（#555555），也可通过 light_color 指定颜色。
    - dark_color 适合资源本身是深色图标、放在暗色按钮上不可见的场景。
    """
    color = (light_color or QColor(85, 85, 85)) if is_light else dark_color
    key = f"color:{color.name()}" if color is not None else "raw"
    if key not in _icon_cache:
        _icon_cache[key] = {}

    cached = _icon_cache[key].get(resource_path)
    if cached is not None:
        return cached

    if color is not None:
        icon = _create_color_icon(resource_path, color)
    else:
        icon = QIcon(resource_path)

    _icon_cache[key][resource_path] = icon
    return icon


def generate_dark_icon_file(resource_path: str, output_dir: str | Path) -> str:
    """从 Qt 资源路径加载白色图标，生成深灰色 (#555555) PNG 并保存。

    如果文件已存在则跳过生成，直接返回路径。

    - resource_path: Qt 资源路径，如 ":/icons/images/icons/cil-cloud-download.png"
    - output_dir:   输出目录绝对路径

    返回: 生成的文件绝对路径（字符串）
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    filename = Path(resource_path).name
    output_path = output_dir / filename
    if output_path.exists():
        return str(output_path)

    img = QImage(resource_path)
    if img.isNull():
        return resource_path

    result = QImage(img.size(), QImage.Format_ARGB32)
    result.fill(Qt.transparent)

    painter = QPainter(result)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.drawImage(0, 0, img)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(result.rect(), QBrush(QColor(85, 85, 85)))
    painter.end()

    result.save(str(output_path), "PNG")
    return str(output_path)


def invert_icon_file(file_path: str) -> QIcon:
    """加载图片文件，反转所有像素颜色，返回 QIcon。

    用于暗色主题下用户自定义图标颜色过深时，反转后提高可见性。
    内部使用 QImage.invertPixels() 做逐像素反转（RGBA 各通道 255 - 原值），保留 alpha 透明度。
    """
    img = QImage(file_path)
    if img.isNull():
        return QIcon(file_path)
    img.invertPixels()
    return QIcon(QPixmap.fromImage(img))


def get_visibility_icon(hidden: bool, color: QColor) -> QIcon:
    """返回共用屏幕/斜线屏幕图标；多尺寸缓存适配表头与高 DPI 按钮。"""
    key = f"visibility:{color.name(QColor.HexArgb)}"
    icons = _icon_cache.setdefault(key, {})
    state = str(bool(hidden))
    if state not in icons:
        icon = QIcon()
        for size in (16, 18, 24, 32, 48, 64):
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.scale(size / 24, size / 24)
            painter.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            outline = QPainterPath()
            outline.addRoundedRect(2, 4, 20, 13, 1, 1)
            painter.drawPath(outline)
            painter.drawLine(QPointF(12, 17), QPointF(12, 21))
            painter.drawLine(QPointF(8, 21), QPointF(16, 21))
            if hidden:
                painter.drawLine(QPointF(3, 3), QPointF(21, 21))
            painter.end()
            icon.addPixmap(pixmap)
        icons[state] = icon
    return icons[state]


def clear_icon_cache():
    """释放主题图标缓存。

    调用方可以在主题切换或主窗口待机释放后调用。已分配给控件的 QIcon 不会受影响，
    只清除本模块为后续复用保留的 Python 引用。
    """
    _icon_cache.clear()
