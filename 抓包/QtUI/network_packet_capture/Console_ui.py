# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'Console_ui.ui'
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
from PySide6.QtWidgets import (QApplication, QGridLayout, QLabel, QSizePolicy,
    QTextEdit, QWidget)

class Ui_test(object):
    def setupUi(self, test):
        if not test.objectName():
            test.setObjectName(u"test")
        test.resize(400, 300)
        self.gridLayout = QGridLayout(test)
        self.gridLayout.setObjectName(u"gridLayout")
        self.label = QLabel(test)
        self.label.setObjectName(u"label")

        self.gridLayout.addWidget(self.label, 0, 0, 1, 1)

        self.text = QTextEdit(test)
        self.text.setObjectName(u"text")

        self.gridLayout.addWidget(self.text, 1, 0, 1, 1)


        self.retranslateUi(test)

        QMetaObject.connectSlotsByName(test)
    # setupUi

    def retranslateUi(self, test):
        test.setWindowTitle(QCoreApplication.translate("test", u"Form", None))
        self.label.setText(QCoreApplication.translate("test", u"\u663e\u793a\u4fe1\u606f:", None))
    # retranslateUi

