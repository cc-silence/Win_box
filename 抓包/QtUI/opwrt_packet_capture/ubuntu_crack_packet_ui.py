# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'ubuntu_crack_packet_ui.ui'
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
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QProgressBar, QPushButton, QSizePolicy,
    QSpacerItem, QVBoxLayout, QWidget)

from QtPlus.MyFrame import Console
from QtPlus.MyWidget import DirSelectWidget

class Ui_UbuntuCrackPacket(object):
    def setupUi(self, UbuntuCrackPacket):
        if not UbuntuCrackPacket.objectName():
            UbuntuCrackPacket.setObjectName(u"UbuntuCrackPacket")
        UbuntuCrackPacket.resize(618, 300)
        self.grid_layout = QGridLayout(UbuntuCrackPacket)
        self.grid_layout.setObjectName(u"grid_layout")
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.container = QFrame(UbuntuCrackPacket)
        self.container.setObjectName(u"container")
        self.container.setFrameShape(QFrame.StyledPanel)
        self.container.setFrameShadow(QFrame.Raised)
        self.layout_setting = QVBoxLayout(self.container)
        self.layout_setting.setObjectName(u"layout_setting")
        self.group_crack = QGroupBox(self.container)
        self.group_crack.setObjectName(u"group_crack")
        self.layout_crack = QVBoxLayout(self.group_crack)
        self.layout_crack.setObjectName(u"layout_crack")
        self.package_path = DirSelectWidget(self.group_crack)
        self.package_path.setObjectName(u"package_path")

        self.layout_crack.addWidget(self.package_path)

        self.horizontalLayout = QHBoxLayout()
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.start_crack_btn = QPushButton(self.group_crack)
        self.start_crack_btn.setObjectName(u"start_crack_btn")

        self.horizontalLayout.addWidget(self.start_crack_btn)

        self.stop_crack_btn = QPushButton(self.group_crack)
        self.stop_crack_btn.setObjectName(u"stop_crack_btn")

        self.horizontalLayout.addWidget(self.stop_crack_btn)

        self.show_password_btn = QPushButton(self.group_crack)
        self.show_password_btn.setObjectName(u"show_password_btn")

        self.horizontalLayout.addWidget(self.show_password_btn)


        self.layout_crack.addLayout(self.horizontalLayout)

        self.horizontalLayout_2 = QHBoxLayout()
        self.horizontalLayout_2.setObjectName(u"horizontalLayout_2")
        self.crack_progress = QProgressBar(self.group_crack)
        self.crack_progress.setObjectName(u"crack_progress")
        self.crack_progress.setValue(0)

        self.horizontalLayout_2.addWidget(self.crack_progress)


        self.layout_crack.addLayout(self.horizontalLayout_2)


        self.layout_setting.addWidget(self.group_crack)

        self.verticalSpacer = QSpacerItem(20, 40, QSizePolicy.Minimum, QSizePolicy.Expanding)

        self.layout_setting.addItem(self.verticalSpacer)


        self.grid_layout.addWidget(self.container, 0, 0, 1, 1)

        self.console = Console(UbuntuCrackPacket)
        self.console.setObjectName(u"console")
        self.console.setFrameShape(QFrame.StyledPanel)
        self.console.setFrameShadow(QFrame.Raised)

        self.grid_layout.addWidget(self.console, 0, 1, 1, 1)


        self.retranslateUi(UbuntuCrackPacket)

        QMetaObject.connectSlotsByName(UbuntuCrackPacket)
    # setupUi

    def retranslateUi(self, UbuntuCrackPacket):
        UbuntuCrackPacket.setWindowTitle(QCoreApplication.translate("UbuntuCrackPacket", u"Form", None))
        self.group_crack.setTitle(QCoreApplication.translate("UbuntuCrackPacket", u"\u7b80\u6613\u8dd1\u5305", None))
        self.start_crack_btn.setText(QCoreApplication.translate("UbuntuCrackPacket", u"\u5f00\u59cb\u7834\u89e3", None))
        self.stop_crack_btn.setText(QCoreApplication.translate("UbuntuCrackPacket", u"\u505c\u6b62\u7834\u89e3", None))
        self.show_password_btn.setText(QCoreApplication.translate("UbuntuCrackPacket", u"\u67e5\u770b\u7834\u51fa\u7684\u5bc6\u7801", None))
        self.crack_progress.setFormat("")
    # retranslateUi

