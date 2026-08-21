import enum

from PySide6.QtCore import QObject, Signal

from modules.ui_manager.network_manager.packet_capture.joblib import PCMessageBase


class PCMessage(QObject, PCMessageBase):
    post_message = Signal([object, PCMessageBase.MessageType])

    class InterfaceMsgType(enum.IntEnum):
        CreateTreeItems = enum.auto()
        UpdateTreeItems = enum.auto()
        ProgressTimeout = enum.auto()

    class ProgressBarMsgType(enum.IntEnum):
        # CreateProgressBar
        # data:
        # {
        #   'text': None,*
        #   'icon': None,*
        #   'format': '%v',*
        #   'minimum': 0,*
        #   'maximum': 1,*
        #   'value': 0,*
        # }

        CreateProgressBar = enum.auto()  # 创建进度条

        # ModifyProgressBar
        # data:
        # {
        #   'text': None,
        #   'icon': None,
        #   'format': '%v',
        #   'minimum': 0,
        #   'maximum': 1,
        #   'value': 0,
        # }
        ModifyProgressBar = enum.auto()  # 修改进度条

        # UpdateProgressBar
        # data:
        # {
        #   'text': None,
        #   'icon': None,
        #   'format': None,
        #   'value': 0,*
        # }
        UpdateProgressBar = enum.auto()  # 更新进度条

        # DeleteProgressBar
        # data: None
        DeleteProgressBar = enum.auto()  # 删除进度条

    CreateTreeItems = InterfaceMsgType.CreateTreeItems
    UpdateTreeItems = InterfaceMsgType.UpdateTreeItems
    ProgressTimeout = InterfaceMsgType.ProgressTimeout
    CreateProgressBar = ProgressBarMsgType.CreateProgressBar
    ModifyProgressBar = ProgressBarMsgType.ModifyProgressBar
    UpdateProgressBar = ProgressBarMsgType.UpdateProgressBar
    DeleteProgressBar = ProgressBarMsgType.DeleteProgressBar

    def __init__(self, parent=None):
        super(PCMessage, self).__init__(parent)
        PCMessageBase.__init__(self)

    def send_message(self, msg, msg_type: PCMessageBase.MessageType):
        with self:
            self.post_message.emit(msg, msg_type)
