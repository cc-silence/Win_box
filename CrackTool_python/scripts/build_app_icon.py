"""Render the original SVG into a multi-resolution Windows ICO, without packaging."""
import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from modules.desktop_shell.application_icon import ICON_RELATIVE_PATH

ICON_SIZES = (16, 20, 24, 32, 48, 64, 128, 256)


def build_icon(source=ROOT / ICON_RELATIVE_PATH, destination=ROOT / "icon.ico"):
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(str(source))
    if not renderer.isValid():
        raise ValueError(f"Invalid SVG: {source}")
    entries, frames = [], []
    offset = 6 + 16 * len(ICON_SIZES)
    for size in ICON_SIZES:
        frame = QImage(size, size, QImage.Format_ARGB32)
        frame.fill(Qt.transparent)
        painter = QPainter(frame)
        try:
            renderer.render(painter)
        finally:
            painter.end()
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.WriteOnly) or not frame.save(buffer, "PNG"):
            raise OSError(f"Cannot encode icon frame: {size}")
        buffer.close()
        payload = bytes(data)
        entries.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0,
                                   1, 32, len(payload), offset))
        frames.append(payload)
        offset += len(payload)
    contents = struct.pack("<HHH", 0, 1, len(frames)) + b"".join(entries + frames)
    destination = Path(destination)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".ico.tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return destination


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication([])
    print(build_icon())
