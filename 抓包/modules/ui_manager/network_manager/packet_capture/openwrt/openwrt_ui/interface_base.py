from collections import namedtuple

import PySide6
from PySide6.QtCore import Qt
from PySide6.QtGui import QMovie
from PySide6.QtWidgets import QWidget, QGridLayout, QSplitter, QVBoxLayout, QPushButton, QSizePolicy

from message import Message
from mlib.app_refresh import AppRefresh
from mlib.loginfo import Logger
from mlib.widgets import Console
from mlib.widgets.progress_bar import LabelProgressBarHeader
from mlib.widgets.tool_group_box import ToolGroupBoxBar
from modules.ui_manager.network_manager.packet_capture.joblib import PCControlCodes, ReportType, ErrorTranslate, \
    PCErrorCodes
from modules.ui_manager.network_manager.packet_capture.openwrt.public.context import OPCContext
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage


class OpenwrtPacketCaptureInterfaceBase(QWidget, AppRefresh):
    name: str

    def __init__(self, context: OPCContext, parent=None):
        super().__init__(parent)
        self.context = context
        self.loading_gif = ":/icons/images/icons/loading.gif"
        self.loading_movie = QMovie(self.loading_gif)
        self.movie_btns = []
        self._progress_bar = None  # 为PCMessage的ProgressBar消息预留

    def set_context(self, context: OPCContext):
        """
        每当切换到当前界面的时候应当设置Context以防止上下文中某些数据不正确
        :param context:
        :return:
        """

        self.context = context

    def setup_ui(self):
        self.vlayout = QVBoxLayout(self)
        self.vlayout.setContentsMargins(0, 0, 0, 0)

        self.grid_layout = QGridLayout()
        self.grid_layout.setContentsMargins(0, 0, 0, 0)

        # self.grid_layout.setSpacing(0)
        self.splitter = QSplitter(self)
        self.splitter.setOrientation(Qt.Vertical)
        self.splitter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.splitter_first_set_sizes = True
        self.grid_layout.addWidget(self.splitter, 0, 0, 1, 5)

        # Container
        self.container = self.create_container(self.splitter)
        self.splitter.addWidget(self.container)

        # Console
        self.console = Console(self.splitter)
        self.splitter.addWidget(self.console)

        self.tool_bar = self.create_tool_bar(Qt.Orientation.Vertical)
        # self.tool_bar.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        self.grid_layout.addWidget(self.tool_bar, 0, 5, 0, 1)
        self.vlayout.addLayout(self.grid_layout)

    def slots(self):
        pass

    def set_header(self, header):
        pass

    def header(self) -> LabelProgressBarHeader:
        pass

    def destroy_header(self):
        pass

    def resizeEvent(self, event: PySide6.QtGui.QResizeEvent) -> None:
        super(OpenwrtPacketCaptureInterfaceBase, self).resizeEvent(event)
        # splitter_first_set_sizes
        if self.splitter.sizes()[1] == 0:
            return
        if not self.splitter_first_set_sizes:
            return
        self.splitter_first_set_sizes = False
        self.splitter.setSizes([self.height() * 0.6, self.height() * 0.4])

    def create_tool_bar(self, orientation) -> ToolGroupBoxBar:
        raise NotImplementedError

    def create_container(self, splitter):
        raise NotImplementedError

    def on_post_message(self, msg, msg_type: PCMessage):
        if msg_type == PCMessage.Control:
            if msg == PCControlCodes.StopAllJob:
                self.context.stop()
                self.context.wait()
        elif msg_type == PCMessage.Report:
            report_type = msg['type']
            report = msg['msg']
            if report_type == ReportType.Info:
                Message.info(report, self)
            elif report_type == ReportType.Warning:
                Message.warning(report, self)
            elif report_type == ReportType.Error:
                Message.error(report, self)
        elif msg_type == PCMessage.ErrorCodes:
            error_codes = msg
            for error_code in error_codes:
                error_text = ErrorTranslate.translate(error_code)
                Message.error(f'error: {error_code}\n{error_text}', self)

                if error_code == PCErrorCodes.OpenwrtSSHNoLogin:  # 如果没有登录ssh则跳转到设置页面
                    self.context.q_object.change_tab.emit('抓包设置')
        elif msg_type == PCMessage.Text:
            self.console.append(msg)
        elif msg_type == PCMessage.Info:
            msg = f'<font style="color: #ffffff;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Warning:
            msg = f'<font style="color: #ffb900;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Error:
            msg = f'<font style="color: #c92a2a;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Running:
            pass
        elif msg_type == PCMessage.Stop:
            pass
        elif msg_type == PCMessage.ProgressBar:
            progress_type = msg['type']
            data = msg['data']
            if progress_type == PCMessage.CreateProgressBar:
                self.destroy_header()
                progress_bar = LabelProgressBarHeader()
                progress_bar.set_text(data['text'])
                progress_bar.set_icon(data['icon'])
                progress_bar.set_format(data['format'])
                progress_bar.set_minimum(data['minimum'])
                progress_bar.set_maximum(data['maximum'])
                progress_bar.set_value(data['value'])
                self.set_header(progress_bar)

            elif progress_type == PCMessage.ModifyProgressBar:
                progress_bar = self.header()
                if progress_bar is None:
                    Logger.warning("ModifyProgressBar失败，尚未创建ProgressBar", stack_info=True)
                    return
                if 'text' in data:
                    progress_bar.set_text(data['text'])
                if 'icon' in data:
                    progress_bar.set_icon(data['icon'])
                if 'format' in data:
                    progress_bar.set_format(data['format'])
                if 'minimum' in data:
                    progress_bar.set_minimum(data['minimum'])
                if 'maximum' in data:
                    progress_bar.set_maximum(data['maximum'])
                if 'value' in data:
                    progress_bar.set_value(data['value'])
            elif progress_type == PCMessage.UpdateProgressBar:
                progress_bar = self.header()
                if progress_bar is None:
                    Logger.warning("UpdateProgressBar失败，尚未创建ProgressBar", stack_info=True)
                    return
                if 'text' in data:
                    progress_bar.set_text(data['text'])
                if 'icon' in data:
                    progress_bar.set_icon(data['icon'])
                if 'format' in data:
                    progress_bar.set_minimum(data['format'])
                progress_bar.set_value(data['value'])
            elif progress_type == PCMessage.DeleteProgressBar:
                self.destroy_header()
                progress_bar = self.header()
                self.set_header(None)
                if progress_bar:
                    progress_bar.hide()
                    progress_bar.deleteLater()
            else:
                Logger.warning("{} 未能失败的ProgressBar消息！".format(progress_type), stack_info=True)

        # print(msg_type, ':', msg)


    def on_page_change(self, page):
        pass



JobButtonMap = namedtuple('JobButtonMap', ['button',
                                           'start_name',
                                           'stop_name',
                                           'start_slot',
                                           'stop_slot'])
