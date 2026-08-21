import os
import pathlib

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget,QLabel,
                               QLineEdit,QPushButton,
                               QFileDialog,QHBoxLayout,QVBoxLayout)

from utils import Utils


class DirSelectWidget(QWidget):
    def __init__(self, name, parent=None):
        super(DirSelectWidget, self).__init__(parent)
        self._name = name
        self.setup_ui()

    def setup_ui(self):
        self.layout_horizontal = QHBoxLayout(self)
        self.name_label = QLabel(self._name, self)
        self.dir_path = QLineEdit(self)
        self.select_dir_btn = QPushButton("选择目录", self)
        self.open_dir_btn = QPushButton("打开目录", self)
        self.layout_horizontal.addWidget(self.name_label)
        self.layout_horizontal.addWidget(self.dir_path)
        self.layout_horizontal.addWidget(self.select_dir_btn)
        self.layout_horizontal.addWidget(self.open_dir_btn)
        self.layout_horizontal.setContentsMargins(0, 0, 0, 0)
        self.setContentsMargins(0, 0, 0, 0)

        self.setAcceptDrops(True)
        self.dir_path.setAcceptDrops(False)

        self.textChanged = self.dir_path.textChanged
        self.editingFinished = self.dir_path.editingFinished
        self.select_dir_btn.clicked.connect(self._select_path)
        self.open_dir_btn.clicked.connect(self._open_path)

    def create_path(self, path):
        if Utils.password:
            if not os.path.exists(path):
                Utils.create_dir(path)
        else:
            path = pathlib.Path(path)
            try:
                if not path.exists():
                    path.mkdir(exist_ok=True)
            except Exception as e:
                print("所选目录没有权限，请重新选择！")

    def _open_path(self):
        out_path = self.dir_path.text()
        if out_path:
            self.create_path(out_path)
        if os.path.exists(out_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(out_path))

    def _select_path(self):
        path = Utils.get_desktop_path()
        dir_name = QFileDialog.getExistingDirectory(self, "选择目录", path)
        if not dir_name:
            return
        self.dir_path.setText(dir_name)

    def text(self):

        return self.dir_path.text()

    def set_text(self, text):
        self.dir_path.setText(text)

    def set_name(self, name):
        self._name = name
        self.name_label.setText(self._name)

    def dragEnterEvent(self, ev) -> None:
        if ev.mimeData().hasUrls():
            ev.accept()
        else:
            ev.ignore()

    def dropEvent(self, ev) -> None:
        if ev.mimeData().hasUrls():
            url = ev.mimeData().urls()[0].toLocalFile()
            if os.path.isdir(url):
                self.set_text(url)
                ev.accept()
                return
        ev.ignore()
