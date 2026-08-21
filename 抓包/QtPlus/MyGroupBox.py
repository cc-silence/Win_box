from PySide6.QtWidgets import QGroupBox

from QtUI.opwrt_packet_capture.openwrt_SSH_setting_group_box_ui import Ui_OpenwrtSSHSettingGroupBox


class OpenwrtSSHSettingGroupBox(QGroupBox, Ui_OpenwrtSSHSettingGroupBox):
    def __init__(self, parent=None):
        super(OpenwrtSSHSettingGroupBox, self).__init__(parent)
        self.setupUi(self)
        self.setTitle('SSH设置')

