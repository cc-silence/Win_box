import getpass
import os
import re
import time
import typing
import unittest
from abc import abstractmethod, ABC

from mlib.file_tool import unique_filename
from mlib.loginfo import get_logger_safe
from mlib.shell_exec import ShellExec
from mlib.ssh_utils import SSHClientWarp
from modules.ui_manager.network_manager.packet_capture.joblib import PCMessageBase
from utils import Utils

LOG = get_logger_safe("pkg_utils")


class AbstractPackageManagement(ABC):

    @abstractmethod
    def is_installed(self, package: str) -> bool:
        """
        检测指定的软件包是否已经安装
        :param package: 软件包名称
        :type package: str
        :return: 已安装返回True反之返回False
        :rtype: bool
        """
        raise NotImplementedError

    @abstractmethod
    def update_list(self):
        """
        更新软件源列表
        :return:
        """
        raise NotImplementedError

    @abstractmethod
    def download(self, packages: typing.Union[typing.List[str], str], dst: str) -> typing.Tuple[bool, typing.List[str]]:
        """
        下载软件包到指定目录
        :param packages: 软件包列表
        :type packages: typing.Union[typing.List[str],str]
        :param dst: 储存目录
        :type dst: str
        :return: (是否下载成功，下载的软件包)
        :rtype: typing.Tuple[bool, typing.List[str]]
        """
        raise NotImplementedError

    @abstractmethod
    def fix_broken(self):
        """
        修复依赖关系
        :return:
        """
        pass

    @abstractmethod
    def contain_packages(self, packages):
        """
        返回软件源中不包含的包
        :param packages:
        :return:
        """
        pass
