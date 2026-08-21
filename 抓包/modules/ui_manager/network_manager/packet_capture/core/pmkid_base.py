import abc
import datetime
import enum
import io
import os
import re
import select
import subprocess
import time

from mlib.file_tool import unique_filename
from mlib.ps_tool import ps_kill
from mlib.shell_exec import ShellExec
from mlib.web_tool import WebTool
from modules.ui_manager.network_manager.packet_capture.joblib import PCContext, JobTypes, ReportType
from modules.ui_manager.network_manager.packet_capture.pkg_utils import PackageManagerFactory, PackageManagerType
from modules.ui_manager.network_manager.packet_capture.pkg_utils.apt_package_manager import AptUtils
from modules.ui_manager.network_manager.packet_capture.public.hccapx_utils import split_hccpax
from modules.ui_manager.network_manager.packet_capture.public.pcapng_utils import pcapng_to_hccapx
from modules.ui_manager.network_manager.packet_capture.public.core import AbstractJob
from modules.ui_manager.network_manager.packet_capture.public.pcap_utils import (verify_hccapx,
                                                                                 verify_pcap,
                                                                                 write_hccapx)
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage
from utils import Utils


class AbstractPmkidPacketCaptureJob(AbstractJob):
    class PCMode(enum.IntEnum):
        Global = enum.auto()
        Filter = enum.auto()

    class AutoFinish:
        prev_time = 0
        prev_table = 0

    def __init__(self, context: PCContext, parent=None):
        super(AbstractPmkidPacketCaptureJob, self).__init__(context, job_type=JobTypes.LJob, parent=parent)
        self.mode = self.PCMode.Global  # 抓包模式
        self.line_processing_time = 0
        self.process = None

    @abc.abstractmethod
    def clean_temp(self):
        raise NotImplementedError

    def init(self, job_thread):
        super(AbstractPmkidPacketCaptureJob, self).init(job_thread)
        self.line_processing_time = 0
        self.process = None

    @abc.abstractmethod
    def job(self):
        raise NotImplementedError

    @abc.abstractmethod
    def clean(self):
        """
        任务被停止时调用，用于清理
        :return:
        """
        raise NotImplementedError

    def save_pcap(self, dumpfile):
        """
        转换抓到的pcapng文件到pcap文件，并保存抓包结果
        :param dumpfile:
        :return:
        """
        context = self.context
        if os.path.exists(dumpfile):
            day = datetime.date.today()
            lt = time.localtime()
            tm_hour, tm_min, tm_sec = lt.tm_hour, lt.tm_min, lt.tm_sec
            id = 'global' if self.mode == self.PCMode.Global else 'filter'
            pcap_name = f'{day}-{tm_hour}-{tm_min}-{tm_sec}-{id}'
            pcap_file = unique_filename(context.save_dir, pcap_name, '.pcap')
            pcap_txt = unique_filename(context.save_dir, pcap_name, '.txt')

            # 测试dump文件是否有效
            test_hc_file = unique_filename(context.work_dir.local_dir, 'test', '.hc22000')
            self.temps.append(test_hc_file)
            ShellExec.sudo_exec(f"hcxpcapngtool -o '{test_hc_file}' '{dumpfile}' 2>/dev/null")
            # 将dump文件转换为pcap包文件
            if os.path.exists(test_hc_file):
                ShellExec.sudo_exec(f"tshark -F pcap -r '{dumpfile}' -w '{pcap_file}' 2>/dev/null")
                # 删除没用的测试文件
                ShellExec.sudo_exec(f"rm -f '{test_hc_file}' 2>/dev/null")

            # 删除原始的 dumpfile.pcapng
            ShellExec.sudo_exec(f"rm -f '{dumpfile}' 2>/dev/null")

            # 存在pcap文件，检测抓到的信号并写出抓包列表
            if os.path.exists(pcap_file):
                wifi_table = verify_pcap(self.context, pcap_file)  # 检查pacp包中的wifi信息
                if wifi_table:
                    try:
                        with open(pcap_txt, 'w') as f:
                            for wifi_brief in wifi_table.values():
                                f.write(wifi_brief)
                    except Exception:
                        pass
                    Utils.open_dir(context.save_dir)
                else:
                    ShellExec.sudo_exec(f"rm -f '{pcap_file}' 2>/dev/null")
                    context.warning('没有抓到有效的握手包，请尝试再次抓包。')

    def save_hccapx(self, dumpfile):
        """
        转换抓到的pcapng文件到hccapx文件，并保存抓包结果
        :param dumpfile:
        :return:
        """

        context = self.context
        work_dir = context.work_dir
        work_dir.sync_dir()

        if os.path.exists(dumpfile):
            # 转换pcapng文件到hccapx格式
            hccapx_file = pcapng_to_hccapx(dumpfile, delete=True)
            if hccapx_file:
                if verify_hccapx(self.context, hccapx_file):
                    # 验证是hccapx是否存在有效包
                    for bssid, data_list in split_hccpax(hccapx_file).items():
                        # 将hccapx中的包单个拆分并保存为bssid对应文件名称的单个包
                        write_hccapx(context.save_dir, bssid, data_list)
                else:
                    context.warning('没有抓到有效的握手包，请尝试再次抓包。')
                ShellExec.sudo_exec(f"rm -f {hccapx_file}")

                Utils.open_dir(context.save_dir)


class AbstractPmkidDownloadJob(AbstractJob):
    name = 'PmkidDownloadJob'

    def get_hcxdumptool_link(self):
        html = WebTool.get_html('http://archive.ubuntu.com/ubuntu/pool/universe/h/hcxdumptool', use_proxy=True)
        link = None
        links = re.findall('<a href=\"(.+?amd64\.deb)\">', html, re.I)
        if links:
            link = max(links)
            if link.startswith('hcxdumptool'):
                link = f'http://archive.ubuntu.com/ubuntu/pool/universe/h/hcxdumptool/{link}'
        return link

    def get_hcxtools_link(self):
        html = WebTool.get_html('https://github.com/ZerBea/hcxtools/releases/latest', use_proxy=True)
        link = None
        links = re.findall('<a href=\"(.+?\.tar\.gz)\"', html)
        if links:
            link = max(links)
            if link.startswith('/'):
                link = f'https://github.com{link}'
        return link
    def aria2c_download(self, link):
        context = self.context
        package_dir = context.install_package_dir
        args = WebTool.aria2c_url(package_dir, link, 1, use_proxy=True)
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        exist_error = False
        download_finish = False
        out_stream = io.TextIOWrapper(process.stdout)
        err_stream = io.TextIOWrapper(process.stderr)
        while True:
            if process.poll() != None:
                break
            if self.status != self.JobStatus.Running:
                ps_kill(process.pid, Utils.password)
                break

            reads = [out_stream.fileno(), err_stream.fileno()]
            ret = select.select(reads, [], [])
            out_line = ''
            err_line = ''
            for fd in ret[0]:
                if fd == out_stream.fileno():
                    out_line = out_stream.readline().strip()
                    if 'MiB' in out_line and 'ETA:' in out_line and not '[DL:' in out_line:
                        progress = re.compile(r'\((.*?)%').findall(out_line)
                        if progress:
                            context.send_message('进度：<font style="color: #22ff22;">%s</font>' % progress[0],
                                                 PCMessage.Info)

                    if '[DL:' in out_line:
                        progress = re.compile(r'\((.*?)%').findall(out_line)
                        if progress:
                            context.send_message('进度：<font style="color: #22ff22;">%s</font>' % progress[0],
                                                 PCMessage.Info)
                    if '(ERR)' in out_line:
                        err_line = out_line
                        out_line = ''
                        context.send_message(err_line,
                                             PCMessage.Error)

                if fd == err_stream.fileno():
                    err_line = err_stream.readline().strip()

                if err_line:
                    exist_error = True

                if '下载结果：' in out_line or '下载已完成' in out_line:
                    download_finish = True
                    break

        try:
            info_text = out_stream.read()
            if '下载结果：' in info_text or '下载已完成' in info_text:
                download_finish = True
            if '(ERR)' in info_text:
                exist_error = True
        except Exception:
            pass

        exit_code = process.poll() if process else 1
        download_finish = (download_finish and not exist_error and exit_code in [0, 11, 12, 13])
        return download_finish, exit_code, bool(exist_error)

    def apt_download(self, packages: list, dist):
        factory = PackageManagerFactory()
        apt = factory.create(PackageManagerType.Apt)
        context = self.context
        #
        exit_code = 1
        undiscovered_packages = []
        AptUtils.backups_apt_conf()
        AptUtils.create_apt_conf()
        try:
            context.text('正在下载：<font style="color:#22ff22;">pmkid的Ubuntu依赖</font>')
            ShellExec.sudo_exec(f"rm -f /var/cache/apt/archives/*.deb")
            # 更新源列表
            apt.update_list()
            undiscovered_packages.extend(apt.contain_packages(packages))
            if undiscovered_packages:
                packages = list(set(packages).difference(undiscovered_packages))

            # 检查修复依赖关系，确保依赖关系正常
            apt.fix_broken()

            # 下载包
            exit_code, download_packages = apt.download(' '.join(packages), dist)
        except RuntimeError as e:
            if 'apt --fix-broken install' in str(e):
                s_err = ("错误：你的系统存在依赖关系损坏，并且软件无法自动为你修复，请尝试手动排查！\n"
                         "请尝试在终端中输入：sudo apt --fix-broken install\n"
                         "如果仍然无法解决问题，请将以上命令的输出信息保存反馈给开发者。")
                self.context.error(s_err)
                self.context.report(ReportType.Error, s_err)
                return False, []
            else:
                s_err = '错误遇到未知的问题，以下是相关的错误输出，请自行尝试解决：\n' + str(e)
                self.context.error(s_err)
                self.context.report(ReportType.Error, s_err)
                return False, []
        finally:
            AptUtils.restore_apt_conf()
        # return bool(exit_code == 0), download_packages, undiscovered_packages
        return exit_code, download_packages, undiscovered_packages

    def sudo_exec(self, cmd):
        proc = ShellExec.sudo_popen(cmd)
        while True and self.status == self.JobStatus.Running:
            if proc.poll() != None:
                break
            if self.status != self.JobStatus.Running:
                break
            time.sleep(0.1)

        if proc.poll() == None:
            ps_kill(proc.pid, Utils.password)
        return proc


class AbstractPmkidInstallJob(AbstractJob):
    name = 'PmkidInstallJob'
    pass


class AbstractCrackPackJob(AbstractJob):
    name = 'CrackPackJob'
    pass
