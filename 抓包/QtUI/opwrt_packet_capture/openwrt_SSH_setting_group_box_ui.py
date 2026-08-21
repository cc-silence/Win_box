# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'openwrt_SSH_setting_group_box_ui.ui'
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
from PySide6.QtWidgets import (QApplication, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSizePolicy, QSpinBox,
    QVBoxLayout, QWidget)

class Ui_OpenwrtSSHSettingGroupBox(object):
    def setupUi(self, OpenwrtSSHSettingGroupBox):
        if not OpenwrtSSHSettingGroupBox.objectName():
            OpenwrtSSHSettingGroupBox.setObjectName(u"OpenwrtSSHSettingGroupBox")
        OpenwrtSSHSettingGroupBox.resize(400, 300)
        self.vertical_layout = QVBoxLayout(OpenwrtSSHSettingGroupBox)
        self.vertical_layout.setObjectName(u"vertical_layout")
        self.horizontalLayout = QHBoxLayout()
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.server_group = QGroupBox(OpenwrtSSHSettingGroupBox)
        self.server_group.setObjectName(u"server_group")
        self.sg_layout = QVBoxLayout(self.server_group)
        self.sg_layout.setObjectName(u"sg_layout")
        self.hbox_ssh_host = QHBoxLayout()
        self.hbox_ssh_host.setObjectName(u"hbox_ssh_host")
        self.ssh_host_label = QLabel(self.server_group)
        self.ssh_host_label.setObjectName(u"ssh_host_label")

        self.hbox_ssh_host.addWidget(self.ssh_host_label)

        self.ssh_host = QLineEdit(self.server_group)
        self.ssh_host.setObjectName(u"ssh_host")

        self.hbox_ssh_host.addWidget(self.ssh_host)


        self.sg_layout.addLayout(self.hbox_ssh_host)

        self.hbox_ssh_port = QHBoxLayout()
        self.hbox_ssh_port.setObjectName(u"hbox_ssh_port")
        self.ssh_port_label = QLabel(self.server_group)
        self.ssh_port_label.setObjectName(u"ssh_port_label")
        sizePolicy = QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.ssh_port_label.sizePolicy().hasHeightForWidth())
        self.ssh_port_label.setSizePolicy(sizePolicy)

        self.hbox_ssh_port.addWidget(self.ssh_port_label)

        self.ssh_port = QSpinBox(self.server_group)
        self.ssh_port.setObjectName(u"ssh_port")

        self.hbox_ssh_port.addWidget(self.ssh_port)


        self.sg_layout.addLayout(self.hbox_ssh_port)


        self.horizontalLayout.addWidget(self.server_group)

        self.authentication_group = QGroupBox(OpenwrtSSHSettingGroupBox)
        self.authentication_group.setObjectName(u"authentication_group")
        self.ag_layout = QVBoxLayout(self.authentication_group)
        self.ag_layout.setObjectName(u"ag_layout")
        self.hbox_ssh_user = QHBoxLayout()
        self.hbox_ssh_user.setObjectName(u"hbox_ssh_user")
        self.ssh_user_label = QLabel(self.authentication_group)
        self.ssh_user_label.setObjectName(u"ssh_user_label")

        self.hbox_ssh_user.addWidget(self.ssh_user_label)

        self.ssh_user = QLineEdit(self.authentication_group)
        self.ssh_user.setObjectName(u"ssh_user")

        self.hbox_ssh_user.addWidget(self.ssh_user)


        self.ag_layout.addLayout(self.hbox_ssh_user)

        self.hbox_ssh_password = QHBoxLayout()
        self.hbox_ssh_password.setObjectName(u"hbox_ssh_password")
        self.ssh_password_label = QLabel(self.authentication_group)
        self.ssh_password_label.setObjectName(u"ssh_password_label")

        self.hbox_ssh_password.addWidget(self.ssh_password_label)

        self.ssh_password = QLineEdit(self.authentication_group)
        self.ssh_password.setObjectName(u"ssh_password")

        self.hbox_ssh_password.addWidget(self.ssh_password)


        self.ag_layout.addLayout(self.hbox_ssh_password)


        self.horizontalLayout.addWidget(self.authentication_group)


        self.vertical_layout.addLayout(self.horizontalLayout)

        self.horizontalLayout_2 = QHBoxLayout()
        self.horizontalLayout_2.setObjectName(u"horizontalLayout_2")
        self.ssh_login_button = QPushButton(OpenwrtSSHSettingGroupBox)
        self.ssh_login_button.setObjectName(u"ssh_login_button")

        self.horizontalLayout_2.addWidget(self.ssh_login_button)


        self.vertical_layout.addLayout(self.horizontalLayout_2)


        self.retranslateUi(OpenwrtSSHSettingGroupBox)

        QMetaObject.connectSlotsByName(OpenwrtSSHSettingGroupBox)
    # setupUi

    def retranslateUi(self, OpenwrtSSHSettingGroupBox):
        OpenwrtSSHSettingGroupBox.setWindowTitle(QCoreApplication.translate("OpenwrtSSHSettingGroupBox", u"Form", None))
        self.server_group.setTitle(QCoreApplication.translate("OpenwrtSSHSettingGroupBox", u"\u670d\u52a1\u5668", None))
        self.ssh_host_label.setText(QCoreApplication.translate("OpenwrtSSHSettingGroupBox", u"\u5730\u5740", None))
        self.ssh_port_label.setText(QCoreApplication.translate("OpenwrtSSHSettingGroupBox", u"\u7aef\u53e3", None))
        self.authentication_group.setTitle(QCoreApplication.translate("OpenwrtSSHSettingGroupBox", u"\u8eab\u4efd\u9a8c\u8bc1", None))
        self.ssh_user_label.setText(QCoreApplication.translate("OpenwrtSSHSettingGroupBox", u"\u7528\u6237", None))
        self.ssh_password_label.setText(QCoreApplication.translate("OpenwrtSSHSettingGroupBox", u"\u5bc6\u7801", None))
        self.ssh_login_button.setText(QCoreApplication.translate("OpenwrtSSHSettingGroupBox", u"\u767b\u5f55", None))
    # retranslateUi

