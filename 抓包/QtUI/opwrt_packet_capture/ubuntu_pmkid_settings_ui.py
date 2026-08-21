# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'ubuntu_pmkid_settings_ui.ui'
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
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSizePolicy, QSpinBox,
    QVBoxLayout, QWidget)

from QtPlus.MyWidget import DirSelectWidget

class Ui_UbuntuPmkidSettings(object):
    def setupUi(self, UbuntuPmkidSettings):
        if not UbuntuPmkidSettings.objectName():
            UbuntuPmkidSettings.setObjectName(u"UbuntuPmkidSettings")
        UbuntuPmkidSettings.resize(666, 408)
        self.grid_layout = QGridLayout(UbuntuPmkidSettings)
        self.grid_layout.setObjectName(u"grid_layout")
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.container = QFrame(UbuntuPmkidSettings)
        self.container.setObjectName(u"container")
        self.container.setFrameShape(QFrame.StyledPanel)
        self.container.setFrameShadow(QFrame.Raised)
        self.layout_setting = QVBoxLayout(self.container)
        self.layout_setting.setObjectName(u"layout_setting")
        self.group_install = QGroupBox(self.container)
        self.group_install.setObjectName(u"group_install")
        self.layout_install = QVBoxLayout(self.group_install)
        self.layout_install.setObjectName(u"layout_install")
        self.horizontalLayout = QHBoxLayout()
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.pmkid_version_label = QLabel(self.group_install)
        self.pmkid_version_label.setObjectName(u"pmkid_version_label")
        sizePolicy = QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.pmkid_version_label.sizePolicy().hasHeightForWidth())
        self.pmkid_version_label.setSizePolicy(sizePolicy)

        self.horizontalLayout.addWidget(self.pmkid_version_label)

        self.pmkid_version = QLabel(self.group_install)
        self.pmkid_version.setObjectName(u"pmkid_version")

        self.horizontalLayout.addWidget(self.pmkid_version)


        self.layout_install.addLayout(self.horizontalLayout)

        self.install_package_path = DirSelectWidget(self.group_install)
        self.install_package_path.setObjectName(u"install_package_path")

        self.layout_install.addWidget(self.install_package_path)

        self.horizontalLayout_2 = QHBoxLayout()
        self.horizontalLayout_2.setObjectName(u"horizontalLayout_2")
        self.proxy_ip_label = QLabel(self.group_install)
        self.proxy_ip_label.setObjectName(u"proxy_ip_label")

        self.horizontalLayout_2.addWidget(self.proxy_ip_label)

        self.proxy_ip = QLineEdit(self.group_install)
        self.proxy_ip.setObjectName(u"proxy_ip")

        self.horizontalLayout_2.addWidget(self.proxy_ip)

        self.proxy_port_label = QLabel(self.group_install)
        self.proxy_port_label.setObjectName(u"proxy_port_label")

        self.horizontalLayout_2.addWidget(self.proxy_port_label)

        self.proxy_port = QSpinBox(self.group_install)
        self.proxy_port.setObjectName(u"proxy_port")
        self.proxy_port.setMaximum(32767)

        self.horizontalLayout_2.addWidget(self.proxy_port)


        self.layout_install.addLayout(self.horizontalLayout_2)

        self.horizontalLayout_3 = QHBoxLayout()
        self.horizontalLayout_3.setObjectName(u"horizontalLayout_3")
        self.start_download_btn = QPushButton(self.group_install)
        self.start_download_btn.setObjectName(u"start_download_btn")
        self.start_download_btn.setMinimumSize(QSize(150, 0))
        self.start_download_btn.setMaximumSize(QSize(150, 16777215))

        self.horizontalLayout_3.addWidget(self.start_download_btn)

        self.stop_download_btn = QPushButton(self.group_install)
        self.stop_download_btn.setObjectName(u"stop_download_btn")
        self.stop_download_btn.setMinimumSize(QSize(150, 0))
        self.stop_download_btn.setMaximumSize(QSize(150, 16777215))

        self.horizontalLayout_3.addWidget(self.stop_download_btn)

        self.start_install_btn = QPushButton(self.group_install)
        self.start_install_btn.setObjectName(u"start_install_btn")
        self.start_install_btn.setMinimumSize(QSize(150, 0))
        self.start_install_btn.setMaximumSize(QSize(150, 16777215))

        self.horizontalLayout_3.addWidget(self.start_install_btn)

        self.stop_install_btn = QPushButton(self.group_install)
        self.stop_install_btn.setObjectName(u"stop_install_btn")
        self.stop_install_btn.setMinimumSize(QSize(150, 0))
        self.stop_install_btn.setMaximumSize(QSize(150, 16777215))

        self.horizontalLayout_3.addWidget(self.stop_install_btn)


        self.layout_install.addLayout(self.horizontalLayout_3)


        self.layout_setting.addWidget(self.group_install)

        self.group_packet_capture = QGroupBox(self.container)
        self.group_packet_capture.setObjectName(u"group_packet_capture")
        self.verticalLayout = QVBoxLayout(self.group_packet_capture)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.horizontalLayout_4 = QHBoxLayout()
        self.horizontalLayout_4.setObjectName(u"horizontalLayout_4")
        self.interface_label = QLabel(self.group_packet_capture)
        self.interface_label.setObjectName(u"interface_label")

        self.horizontalLayout_4.addWidget(self.interface_label)

        self.interface = QComboBox(self.group_packet_capture)
        self.interface.setObjectName(u"interface")

        self.horizontalLayout_4.addWidget(self.interface)

        self.scan_interface = QPushButton(self.group_packet_capture)
        self.scan_interface.setObjectName(u"scan_interface")

        self.horizontalLayout_4.addWidget(self.scan_interface)


        self.verticalLayout.addLayout(self.horizontalLayout_4)

        self.save_path = DirSelectWidget(self.group_packet_capture)
        self.save_path.setObjectName(u"save_path")

        self.verticalLayout.addWidget(self.save_path)

        self.horizontalLayout_6 = QHBoxLayout()
        self.horizontalLayout_6.setObjectName(u"horizontalLayout_6")
        self.signal_scan_time_label = QLabel(self.group_packet_capture)
        self.signal_scan_time_label.setObjectName(u"signal_scan_time_label")

        self.horizontalLayout_6.addWidget(self.signal_scan_time_label)

        self.signal_scan_time = QSpinBox(self.group_packet_capture)
        self.signal_scan_time.setObjectName(u"signal_scan_time")
        self.signal_scan_time.setMinimum(5)
        self.signal_scan_time.setMaximum(120)

        self.horizontalLayout_6.addWidget(self.signal_scan_time)


        self.verticalLayout.addLayout(self.horizontalLayout_6)

        self.horizontalLayout_7 = QHBoxLayout()
        self.horizontalLayout_7.setObjectName(u"horizontalLayout_7")
        self.interface_update_interval_label = QLabel(self.group_packet_capture)
        self.interface_update_interval_label.setObjectName(u"interface_update_interval_label")

        self.horizontalLayout_7.addWidget(self.interface_update_interval_label)

        self.interface_update_interval = QSpinBox(self.group_packet_capture)
        self.interface_update_interval.setObjectName(u"interface_update_interval")
        self.interface_update_interval.setMinimum(1)
        self.interface_update_interval.setMaximum(60)

        self.horizontalLayout_7.addWidget(self.interface_update_interval)


        self.verticalLayout.addLayout(self.horizontalLayout_7)

        self.horizontalLayout_8 = QHBoxLayout()
        self.horizontalLayout_8.setObjectName(u"horizontalLayout_8")
        self.auto_finish_time_label = QLabel(self.group_packet_capture)
        self.auto_finish_time_label.setObjectName(u"auto_finish_time_label")

        self.horizontalLayout_8.addWidget(self.auto_finish_time_label)

        self.auto_finish_time = QSpinBox(self.group_packet_capture)
        self.auto_finish_time.setObjectName(u"auto_finish_time")
        self.auto_finish_time.setMaximum(3600)

        self.horizontalLayout_8.addWidget(self.auto_finish_time)


        self.verticalLayout.addLayout(self.horizontalLayout_8)

        self.horizontalLayout_9 = QHBoxLayout()
        self.horizontalLayout_9.setObjectName(u"horizontalLayout_9")
        self.auto_open_dir_label = QLabel(self.group_packet_capture)
        self.auto_open_dir_label.setObjectName(u"auto_open_dir_label")

        self.horizontalLayout_9.addWidget(self.auto_open_dir_label)

        self.auto_open_dir = QCheckBox(self.group_packet_capture)
        self.auto_open_dir.setObjectName(u"auto_open_dir")

        self.horizontalLayout_9.addWidget(self.auto_open_dir)


        self.verticalLayout.addLayout(self.horizontalLayout_9)


        self.layout_setting.addWidget(self.group_packet_capture)


        self.grid_layout.addWidget(self.container, 0, 0, 1, 1)


        self.retranslateUi(UbuntuPmkidSettings)

        QMetaObject.connectSlotsByName(UbuntuPmkidSettings)
    # setupUi

    def retranslateUi(self, UbuntuPmkidSettings):
        UbuntuPmkidSettings.setWindowTitle(QCoreApplication.translate("UbuntuPmkidSettings", u"Form", None))
        self.group_install.setTitle(QCoreApplication.translate("UbuntuPmkidSettings", u"Pmkid\u5b89\u88c5", None))
        self.pmkid_version_label.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u5b89\u88c5\u7248\u672c\uff1a", None))
        self.pmkid_version.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u5c1a\u672a\u5b89\u88c5", None))
#if QT_CONFIG(tooltip)
        self.install_package_path.setToolTip(QCoreApplication.translate("UbuntuPmkidSettings", u"Pmkid\u5b89\u88c5\u5305\u7684\u5b58\u50a8\u4e0e\u4e0b\u8f7d\u8def\u5f84\uff0c\u4e0b\u8f7d\u6216\u5b89\u88c5\u65f6\u5fc5\u987b\u8bbe\u7f6e\u8be5\u8def\u5f84\uff01", None))
#endif // QT_CONFIG(tooltip)
        self.proxy_ip_label.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"http\u4ee3\u7406\uff1a", None))
        self.proxy_port_label.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u7aef\u53e3\u8bbe\u7f6e\uff1a", None))
#if QT_CONFIG(tooltip)
        self.proxy_port.setToolTip(QCoreApplication.translate("UbuntuPmkidSettings", u"http\u4ee3\u7406\u7684\u7aef\u53e3", None))
#endif // QT_CONFIG(tooltip)
        self.start_download_btn.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u5f00\u59cb\u4e0b\u8f7d", None))
        self.stop_download_btn.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u505c\u6b62\u4e0b\u8f7d", None))
        self.start_install_btn.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u5f00\u59cb\u5b89\u88c5", None))
        self.stop_install_btn.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u505c\u6b62\u5b89\u88c5", None))
        self.group_packet_capture.setTitle(QCoreApplication.translate("UbuntuPmkidSettings", u"\u6293\u5305\u8bbe\u7f6e", None))
        self.interface_label.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u7f51\u5361\uff1a", None))
        self.scan_interface.setText("")
#if QT_CONFIG(tooltip)
        self.save_path.setToolTip(QCoreApplication.translate("UbuntuPmkidSettings", u"\u6293\u5230\u5305\u4e4b\u540e\u7684\u9ed8\u8ba4\u50a8\u5b58\u8def\u5f84\uff0c\u5fc5\u987b\u8bbe\u7f6e\uff0c\u5426\u5219\u8f6f\u4ef6\u4e0d\u4f1a\u8fdb\u884c\u6293\u5305\u3002", None))
#endif // QT_CONFIG(tooltip)
        self.signal_scan_time_label.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u4fe1\u53f7\u626b\u63cf\u65f6\u95f4\uff1a", None))
#if QT_CONFIG(tooltip)
        self.signal_scan_time.setToolTip(QCoreApplication.translate("UbuntuPmkidSettings", u"\u4fe1\u53f7\u626b\u63cf\u65f6\u957f\uff0c\n"
"\u626b\u63cf\u4fe1\u53f7\u65f6\u4f1a\u626b\u63cf\u8bbe\u7f6e\u7684\u65f6\u957f\uff0c\n"
"\u8303\u56f4\u662f:5-120", None))
#endif // QT_CONFIG(tooltip)
        self.signal_scan_time.setSuffix(QCoreApplication.translate("UbuntuPmkidSettings", u"\u79d2", None))
        self.interface_update_interval_label.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u754c\u9762\u5237\u65b0\u95f4\u9694\uff1a", None))
#if QT_CONFIG(tooltip)
        self.interface_update_interval.setToolTip(QCoreApplication.translate("UbuntuPmkidSettings", u"\u754c\u9762\u5237\u65b0\u7684\u95f4\u9694\u65f6\u95f4\uff0c\n"
"\u6293\u5305\u65f6\u4f1a\u6839\u636e\u8be5\u65f6\u95f4\u81ea\u52a8\u68c0\u6d4b\u662f\u5426\u6293\u5230\u5305\u5e76\u663e\u793a\u5230\u754c\u9762,\n"
"\u8303\u56f4\u65f61-60\u79d2", None))
#endif // QT_CONFIG(tooltip)
        self.interface_update_interval.setSuffix(QCoreApplication.translate("UbuntuPmkidSettings", u"\u79d2", None))
        self.auto_finish_time_label.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u81ea\u52a8\u7ed3\u675f\u65f6\u95f4\uff1a", None))
        self.auto_finish_time.setSuffix(QCoreApplication.translate("UbuntuPmkidSettings", u"\u79d2", None))
        self.auto_open_dir_label.setText(QCoreApplication.translate("UbuntuPmkidSettings", u"\u81ea\u52a8\u6253\u5f00\u76ee\u5f55\uff1a", None))
#if QT_CONFIG(tooltip)
        self.auto_open_dir.setToolTip(QCoreApplication.translate("UbuntuPmkidSettings", u"\u6293\u5305\u7ed3\u675f\u540e\u81ea\u52a8\u6253\u5f00\u4fdd\u5b58\u76ee\u5f55", None))
#endif // QT_CONFIG(tooltip)
        self.auto_open_dir.setText("")
    # retranslateUi

