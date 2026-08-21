# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'dir_select_widget_ui.ui'
##
## Created by: Qt User Interface Compiler version 6.3.0
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor,
    QFont, QFontDatabase, QGradient, QIcon,
    QImage, QKeySequence, QLinearGradient, QPainter,
    QPalette, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QWidget)

class Ui_DirSelectWidget(object):
    def setupUi(self, DirSelectWidget):
        if not DirSelectWidget.objectName():
            DirSelectWidget.setObjectName(u"DirSelectWidget")
        DirSelectWidget.resize(400, 32)
        DirSelectWidget.setAcceptDrops(True)
        self.layout_horizontal = QHBoxLayout(DirSelectWidget)
        self.layout_horizontal.setObjectName(u"layout_horizontal")
        self.layout_horizontal.setContentsMargins(0, 0, 0, 0)
        self.name_label = QLabel(DirSelectWidget)
        self.name_label.setObjectName(u"name_label")

        self.layout_horizontal.addWidget(self.name_label)

        self.dir_path = QLineEdit(DirSelectWidget)
        self.dir_path.setObjectName(u"dir_path")
        self.dir_path.setAcceptDrops(False)

        self.layout_horizontal.addWidget(self.dir_path)

        self.select_dir_btn = QPushButton(DirSelectWidget)
        self.select_dir_btn.setObjectName(u"select_dir_btn")

        self.layout_horizontal.addWidget(self.select_dir_btn)

        self.open_dir_btn = QPushButton(DirSelectWidget)
        self.open_dir_btn.setObjectName(u"open_dir_btn")

        self.layout_horizontal.addWidget(self.open_dir_btn)


        self.retranslateUi(DirSelectWidget)

        QMetaObject.connectSlotsByName(DirSelectWidget)
    # setupUi

    def retranslateUi(self, DirSelectWidget):
        DirSelectWidget.setWindowTitle(QCoreApplication.translate("DirSelectWidget", u"Form", None))
        self.name_label.setText(QCoreApplication.translate("DirSelectWidget", u"TextLabel", None))
        self.select_dir_btn.setText(QCoreApplication.translate("DirSelectWidget", u"\u9009\u62e9\u76ee\u5f55", None))
        self.open_dir_btn.setText(QCoreApplication.translate("DirSelectWidget", u"\u6253\u5f00\u76ee\u5f55", None))
    # retranslateUi

