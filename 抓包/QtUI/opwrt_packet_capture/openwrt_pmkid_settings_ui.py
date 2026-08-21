# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'openwrt_pmkid_settings_ui.ui'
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
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QSpacerItem,
    QSpinBox, QVBoxLayout, QWidget)

from QtPlus.MyFrame import Console
from QtPlus.MyGroupBox import OpenwrtSSHSettingGroupBox
from QtPlus.MyWidget import DirSelectWidget

class Ui_OpenwrtPmkidSettings(object):
    def setupUi(self, OpenwrtPmkidSettings):
        if not OpenwrtPmkidSettings.objectName():
            OpenwrtPmkidSettings.setObjectName(u"OpenwrtPmkidSettings")
        OpenwrtPmkidSettings.resize(756, 663)
        self.grid_layout = QGridLayout(OpenwrtPmkidSettings)
        self.grid_layout.setObjectName(u"grid_layout")
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.console = Console(OpenwrtPmkidSettings)
        self.console.setObjectName(u"console")
        self.console.setFrameShape(QFrame.StyledPanel)
        self.console.setFrameShadow(QFrame.Raised)

        self.grid_layout.addWidget(self.console, 0, 2, 1, 1)

        self.container = QScrollArea(OpenwrtPmkidSettings)
        self.container.setObjectName(u"container")
        self.container.setWidgetResizable(True)
        self.contents_widget = QWidget()
        self.contents_widget.setObjectName(u"contents_widget")
        self.contents_widget.setGeometry(QRect(0, 0, 738, 661))
        self.layout_setting = QVBoxLayout(self.contents_widget)
        self.layout_setting.setObjectName(u"layout_setting")
        self.ssh_setting_group = OpenwrtSSHSettingGroupBox(self.contents_widget)
        self.ssh_setting_group.setObjectName(u"ssh_setting_group")

        self.layout_setting.addWidget(self.ssh_setting_group)

        self.group_install = QGroupBox(self.contents_widget)
        self.group_install.setObjectName(u"group_install")
        self.layout_install = QVBoxLayout(self.group_install)
        self.layout_install.setObjectName(u"layout_install")
        self.gridLayout = QGridLayout()
        self.gridLayout.setObjectName(u"gridLayout")
        self.gridLayout.setContentsMargins(-1, 0, -1, 0)
        self.reaver_version = QLabel(self.group_install)
        self.reaver_version.setObjectName(u"reaver_version")

        self.gridLayout.addWidget(self.reaver_version, 2, 1, 1, 1)

        self.pmkid_checkbox = QCheckBox(self.group_install)
        self.pmkid_checkbox.setObjectName(u"pmkid_checkbox")

        self.gridLayout.addWidget(self.pmkid_checkbox, 0, 0, 1, 1)

        self.pmkid_version = QLabel(self.group_install)
        self.pmkid_version.setObjectName(u"pmkid_version")

        self.gridLayout.addWidget(self.pmkid_version, 0, 1, 1, 1)

        self.tcpdump_checkbox = QCheckBox(self.group_install)
        self.tcpdump_checkbox.setObjectName(u"tcpdump_checkbox")

        self.gridLayout.addWidget(self.tcpdump_checkbox, 1, 0, 1, 1)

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


        self.gridLayout.addLayout(self.horizontalLayout_2, 5, 0, 1, 2)

        self.reaver_checkbox = QCheckBox(self.group_install)
        self.reaver_checkbox.setObjectName(u"reaver_checkbox")

        self.gridLayout.addWidget(self.reaver_checkbox, 2, 0, 1, 1)

        self.nfs_checkbox = QCheckBox(self.group_install)
        self.nfs_checkbox.setObjectName(u"nfs_checkbox")

        self.gridLayout.addWidget(self.nfs_checkbox, 3, 0, 1, 1)

        self.install_package_path = DirSelectWidget(self.group_install)
        self.install_package_path.setObjectName(u"install_package_path")

        self.gridLayout.addWidget(self.install_package_path, 4, 0, 1, 2)

        self.tcpdump_version = QLabel(self.group_install)
        self.tcpdump_version.setObjectName(u"tcpdump_version")

        self.gridLayout.addWidget(self.tcpdump_version, 1, 1, 1, 1)

        self.nfs_version = QLabel(self.group_install)
        self.nfs_version.setObjectName(u"nfs_version")

        self.gridLayout.addWidget(self.nfs_version, 3, 1, 1, 1)

        self.horizontalLayout_3 = QHBoxLayout()
        self.horizontalLayout_3.setObjectName(u"horizontalLayout_3")
        self.start_download_btn = QPushButton(self.group_install)
        self.start_download_btn.setObjectName(u"start_download_btn")

        self.horizontalLayout_3.addWidget(self.start_download_btn)

        self.stop_download_btn = QPushButton(self.group_install)
        self.stop_download_btn.setObjectName(u"stop_download_btn")

        self.horizontalLayout_3.addWidget(self.stop_download_btn)

        self.start_install_btn = QPushButton(self.group_install)
        self.start_install_btn.setObjectName(u"start_install_btn")

        self.horizontalLayout_3.addWidget(self.start_install_btn)

        self.stop_install_btn = QPushButton(self.group_install)
        self.stop_install_btn.setObjectName(u"stop_install_btn")

        self.horizontalLayout_3.addWidget(self.stop_install_btn)


        self.gridLayout.addLayout(self.horizontalLayout_3, 6, 0, 1, 2)


        self.layout_install.addLayout(self.gridLayout)


        self.layout_setting.addWidget(self.group_install)

        self.group_packet_capture = QGroupBox(self.contents_widget)
        self.group_packet_capture.setObjectName(u"group_packet_capture")
        self.layout_packet_capture = QVBoxLayout(self.group_packet_capture)
        self.layout_packet_capture.setObjectName(u"layout_packet_capture")
        self.horizontalLayout_4 = QHBoxLayout()
        self.horizontalLayout_4.setObjectName(u"horizontalLayout_4")
        self.os_ver_label = QLabel(self.group_packet_capture)
        self.os_ver_label.setObjectName(u"os_ver_label")

        self.horizontalLayout_4.addWidget(self.os_ver_label)

        self.os_ver = QLabel(self.group_packet_capture)
        self.os_ver.setObjectName(u"os_ver")

        self.horizontalLayout_4.addWidget(self.os_ver)

        self.horizontalSpacer = QSpacerItem(40, 20, QSizePolicy.Expanding, QSizePolicy.Minimum)

        self.horizontalLayout_4.addItem(self.horizontalSpacer)


        self.layout_packet_capture.addLayout(self.horizontalLayout_4)

        self.horizontalLayout_5 = QHBoxLayout()
        self.horizontalLayout_5.setObjectName(u"horizontalLayout_5")
        self.frequency_band_text_label = QLabel(self.group_packet_capture)
        self.frequency_band_text_label.setObjectName(u"frequency_band_text_label")

        self.horizontalLayout_5.addWidget(self.frequency_band_text_label)

        self.frequency_band_text = QLabel(self.group_packet_capture)
        self.frequency_band_text.setObjectName(u"frequency_band_text")

        self.horizontalLayout_5.addWidget(self.frequency_band_text)

        self.horizontalSpacer_2 = QSpacerItem(40, 20, QSizePolicy.Expanding, QSizePolicy.Minimum)

        self.horizontalLayout_5.addItem(self.horizontalSpacer_2)


        self.layout_packet_capture.addLayout(self.horizontalLayout_5)

        self.save_path = DirSelectWidget(self.group_packet_capture)
        self.save_path.setObjectName(u"save_path")

        self.layout_packet_capture.addWidget(self.save_path)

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


        self.layout_packet_capture.addLayout(self.horizontalLayout_6)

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


        self.layout_packet_capture.addLayout(self.horizontalLayout_7)

        self.horizontalLayout_8 = QHBoxLayout()
        self.horizontalLayout_8.setObjectName(u"horizontalLayout_8")
        self.auto_open_dir_label = QLabel(self.group_packet_capture)
        self.auto_open_dir_label.setObjectName(u"auto_open_dir_label")

        self.horizontalLayout_8.addWidget(self.auto_open_dir_label)

        self.auto_open_dir = QCheckBox(self.group_packet_capture)
        self.auto_open_dir.setObjectName(u"auto_open_dir")

        self.horizontalLayout_8.addWidget(self.auto_open_dir)


        self.layout_packet_capture.addLayout(self.horizontalLayout_8)


        self.layout_setting.addWidget(self.group_packet_capture)

        self.crack_password = QGroupBox(self.contents_widget)
        self.crack_password.setObjectName(u"crack_password")
        self.crack_password.setCheckable(False)
        self.gridLayout_2 = QGridLayout(self.crack_password)
        self.gridLayout_2.setObjectName(u"gridLayout_2")
        self.select_password = QPushButton(self.crack_password)
        self.select_password.setObjectName(u"select_password")

        self.gridLayout_2.addWidget(self.select_password, 2, 2, 1, 1)

        self.password_path = QLineEdit(self.crack_password)
        self.password_path.setObjectName(u"password_path")

        self.gridLayout_2.addWidget(self.password_path, 2, 1, 1, 1)

        self.label = QLabel(self.crack_password)
        self.label.setObjectName(u"label")

        self.gridLayout_2.addWidget(self.label, 2, 0, 1, 1)

        self.password_num = QLabel(self.crack_password)
        self.password_num.setObjectName(u"password_num")

        self.gridLayout_2.addWidget(self.password_num, 1, 0, 1, 1)


        self.layout_setting.addWidget(self.crack_password)

        self.verticalSpacer = QSpacerItem(20, 40, QSizePolicy.Minimum, QSizePolicy.Expanding)

        self.layout_setting.addItem(self.verticalSpacer)

        self.container.setWidget(self.contents_widget)

        self.grid_layout.addWidget(self.container, 0, 0, 1, 1)


        self.retranslateUi(OpenwrtPmkidSettings)

        QMetaObject.connectSlotsByName(OpenwrtPmkidSettings)
    # setupUi

    def retranslateUi(self, OpenwrtPmkidSettings):
        OpenwrtPmkidSettings.setWindowTitle(QCoreApplication.translate("OpenwrtPmkidSettings", u"Form", None))
        self.ssh_setting_group.setTitle(QCoreApplication.translate("OpenwrtPmkidSettings", u"SSH\u8bbe\u7f6e", None))
        self.group_install.setTitle(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u6293\u5305\u4f9d\u8d56\u5b89\u88c5", None))
        self.reaver_version.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u672a\u5b89\u88c5", None))
        self.pmkid_checkbox.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"Pmkid", None))
        self.pmkid_version.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u672a\u5b89\u88c5", None))
        self.tcpdump_checkbox.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u5e38\u89c4\u6293\u5305", None))
        self.proxy_ip_label.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"http\u4ee3\u7406\uff1a", None))
#if QT_CONFIG(tooltip)
        self.proxy_ip.setToolTip(QCoreApplication.translate("OpenwrtPmkidSettings", u"http\u4ee3\u7406\u7684IP", None))
#endif // QT_CONFIG(tooltip)
        self.proxy_port_label.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u7aef\u53e3\u8bbe\u7f6e\uff1a", None))
#if QT_CONFIG(tooltip)
        self.proxy_port.setToolTip(QCoreApplication.translate("OpenwrtPmkidSettings", u"http\u4ee3\u7406\u7684\u7aef\u53e3", None))
#endif // QT_CONFIG(tooltip)
        self.reaver_checkbox.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u79d2Pin", None))
#if QT_CONFIG(tooltip)
        self.nfs_checkbox.setToolTip(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u7f51\u7edc\u6587\u4ef6\u7cfb\u7edf\u5171\u4eab\u865a\u62df\u673a\u7684\u50a8\u5b58\u7a7a\u95f4\u7ed9\u8def\u7531\u5668\n"
"\u6765\u89e3\u51b3\u6293\u5305\u65f6\u8def\u7531\u5668\u50a8\u5b58\u8fc7\u5c0f\u7684\u95ee\u9898", None))
#endif // QT_CONFIG(tooltip)
        self.nfs_checkbox.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"NFS\u5171\u4eab", None))
#if QT_CONFIG(tooltip)
        self.install_package_path.setToolTip(QCoreApplication.translate("OpenwrtPmkidSettings", u"Pmkid\u5b89\u88c5\u5305\u7684\u5b58\u50a8\u4e0e\u4e0b\u8f7d\u8def\u5f84\uff0c\u4e0b\u8f7d\u6216\u5b89\u88c5\u65f6\u5fc5\u987b\u8bbe\u7f6e\u8be5\u8def\u5f84\uff01", None))
#endif // QT_CONFIG(tooltip)
        self.tcpdump_version.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u672a\u5b89\u88c5", None))
        self.nfs_version.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u672a\u5b89\u88c5", None))
        self.start_download_btn.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u5f00\u59cb\u4e0b\u8f7d", None))
        self.stop_download_btn.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u505c\u6b62\u4e0b\u8f7d", None))
        self.start_install_btn.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u5f00\u59cb\u5b89\u88c5", None))
        self.stop_install_btn.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u505c\u6b62\u5b89\u88c5", None))
        self.group_packet_capture.setTitle(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u6293\u5305\u8bbe\u7f6e", None))
        self.os_ver_label.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u7cfb\u7edf\u7248\u672c\uff1a", None))
        self.os_ver.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u672a\u77e5", None))
        self.frequency_band_text_label.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u8def\u7531\u5668\u9891\u6bb5\uff1a", None))
        self.frequency_band_text.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u672a\u77e5", None))
#if QT_CONFIG(tooltip)
        self.save_path.setToolTip(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u6293\u5230\u5305\u4e4b\u540e\u7684\u9ed8\u8ba4\u50a8\u5b58\u8def\u5f84\uff0c\u5fc5\u987b\u8bbe\u7f6e\uff0c\u5426\u5219\u8f6f\u4ef6\u4e0d\u4f1a\u8fdb\u884c\u6293\u5305\u3002", None))
#endif // QT_CONFIG(tooltip)
        self.signal_scan_time_label.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u4fe1\u53f7\u626b\u63cf\u65f6\u95f4\uff1a", None))
#if QT_CONFIG(tooltip)
        self.signal_scan_time.setToolTip(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u4fe1\u53f7\u626b\u63cf\u65f6\u957f\uff0c\n"
"\u626b\u63cf\u4fe1\u53f7\u65f6\u4f1a\u626b\u63cf\u8bbe\u7f6e\u7684\u65f6\u957f\uff0c\n"
"\u8303\u56f4\u662f:5-120", None))
#endif // QT_CONFIG(tooltip)
        self.signal_scan_time.setSuffix(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u79d2", None))
        self.interface_update_interval_label.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u754c\u9762\u5237\u65b0\u95f4\u9694\uff1a", None))
#if QT_CONFIG(tooltip)
        self.interface_update_interval.setToolTip(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u754c\u9762\u5237\u65b0\u7684\u95f4\u9694\u65f6\u95f4\uff0c\n"
"\u6293\u5305\u65f6\u4f1a\u6839\u636e\u8be5\u65f6\u95f4\u81ea\u52a8\u68c0\u6d4b\u662f\u5426\u6293\u5230\u5305\u5e76\u663e\u793a\u5230\u754c\u9762\n"
"\u8303\u56f4\u65f61-60\u79d2", None))
#endif // QT_CONFIG(tooltip)
        self.interface_update_interval.setSuffix(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u79d2", None))
        self.auto_open_dir_label.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u81ea\u52a8\u6253\u5f00\u76ee\u5f55\uff1a", None))
#if QT_CONFIG(tooltip)
        self.auto_open_dir.setToolTip(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u6293\u5305\u7ed3\u675f\u540e\u81ea\u52a8\u6253\u5f00\u4fdd\u5b58\u76ee\u5f55", None))
#endif // QT_CONFIG(tooltip)
        self.auto_open_dir.setText("")
        self.crack_password.setTitle(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u731c\u5bc6\u7801\u8bbe\u7f6e", None))
        self.select_password.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u9009\u62e9\u5bc6\u7801\u6587\u4ef6", None))
        self.label.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u5bc6\u7801\u8def\u5f84\uff1a", None))
        self.password_num.setText(QCoreApplication.translate("OpenwrtPmkidSettings", u"\u5bc6\u7801\u6570\u91cf\uff1a", None))
    # retranslateUi

