import enum
import logging
import os
import re
import subprocess
import sys
import platform
import tempfile

import psutil
from PySide6.QtCore import (Qt, QUrl)
from PySide6.QtGui import (QDesktopServices, )
from PySide6.QtWidgets import (QApplication, QGroupBox, QSizePolicy, QVBoxLayout,
                               QLabel, )

import _globals
from message import Message
from mlib import loginfo, get_app
from password import Password
from shell_command import Command
import getpass

class PresetID(enum.IntEnum):
    PmkidPackage = enum.auto()
    pass


PresetDict = {
    PresetID.PmkidPackage: lambda: os.path.join(Utils.preset_path, 'NetworkManager', 'Pmkid', 'Package')
}


class Utils(object):
    debug = True
    password = ""

    tool_box = "工具箱"
    name = "薄荷"
    btn_icon_pattern = re.compile("background-image.*?url\((.*?)\).*?;")
    foreground_color = "color: rgb(210, 210, 210)"
    version_tuple = (2, 3, 5, "", -1, 0)
    version = f"v{version_tuple[0]}.{version_tuple[1]}.{version_tuple[2]}"

    beta = ""
    # beta = ""
    title = f"{name} {tool_box} {version} {beta}"
    author = "Mint Developer"
    author_cn = "薄荷开发"

    max_scr_width = 1920
    max_scr_height = 1080
    # 1920*1080分辨率 下的窗口大小
    max_win_width = 1300  # / 1920
    max_win_height = 800  # / 1080

    min_scr_width = 1366
    min_scr_height = 768
    # 13666 * 768 分辨率下的窗口大小
    min_win_width = 1105  # / 1366
    min_win_height = 680  # / 768

    # pyside中没有找到qApp，存储一份
    app = None  # type: QApplication
    args = None  # 解析通过命令行传入的信息（这是个类）

    font_size = 13
    
    # 根据平台设置日志文件路径
    if platform.system() == 'Windows':
        log_file = os.path.join(tempfile.gettempdir(), "薄荷日志.log")
    else:
        log_file = "/tmp/薄荷日志.log"

    # 日志配置
    logging.basicConfig(filename=log_file,
                        level=_globals.LOG_LEVEL,
                        format=_globals.LOG_FORMAT,
                        filemode='a')  # 显示指定模式为 a
    
    # 根据平台设置软件路径
    if platform.system() == 'Windows':
        software_path = os.path.join(os.path.expanduser('~'), 'AppData', 'Local', '薄荷', 'software')
    else:
        software_path = "/home/software"

    for handler in logging.root.handlers:
        handler.addFilter(loginfo.LogFilter())

    execute_path = os.path.dirname(__file__)
    themes_path = f"{execute_path}/themes"
    plugins_path = f"{execute_path}/plugins"
    scripts_path = f"{execute_path}/scripts"
    preset_path = f"{execute_path}/preset"

    CloseConsole = 0
    KeepConsole = 1
    #
    A_INDEX = 0
    B_INDEX = 1
    C_INDEX = 2
    A = 'A'
    B = 'B'
    C = 'C'
    SystemTable = {
        A_INDEX: A,
        B_INDEX: B,
        C_INDEX: C,
        A: A_INDEX,
        B: B_INDEX,
        C: C_INDEX,
    }
    themes = []
    
    # 根据平台设置配置文件路径
    if platform.system() == 'Windows':
        config_path = os.path.join(os.getenv('APPDATA', os.path.expanduser('~\\AppData\\Roaming')), name, '')
    else:
        config_path = f"{os.path.expanduser('~')}/.config/{name}/"

    """
    界面UI的属性参数
    """
    EnableCustomTitleBar = True
    MenuWidth = 220  # 点击菜单最上边小横线显示的宽度
    LeftBoxWidth = 200  # 点击菜单显示的宽度
    RightBoxWidth = 200  # 点击右上角齿轮的宽度
    TimeAnimation = 100
    MainMenuWidth = 60

    # 按钮颜色
    BtnLeftBoxColor = "background-color: rgb(44, 49, 58);"
    BtnRightBoxColor = "background-color: rgb(255, 121, 198);"

    # 更新模块对配置文件的设置但在换家模块获取不到，都添加到此处，方便设置
    global_functions = {}

    lsb_version = "Linuxmint-20"

    @classmethod
    def current_system(cls):
        return cls.app.config_manager['global']['system']

    @staticmethod
    def calc_interpolation(scr_length, max_scr, min_scr, max_win, min_win):
        # 公式 在1920 和 1366 之间的百分比
        max_ratio = max_win / max_scr
        min_ratio = min_win / min_scr
        normal = max_ratio - min_ratio

        width_ratio = (scr_length - min_scr) / (max_scr - min_scr)
        increase = normal * width_ratio + min_ratio
        win_len = scr_length * increase
        return win_len

    @classmethod
    def calc_win_width_height(cls, scr_width, scr_height):
        # 通过屏幕宽度计算 窗口宽度

        # 传进来的分辨率规格化到 最大与最小之间，当前最大与最小属于增长势，非线性（不然也不大费周折计算了）
        # 因着是非线性，所以如果屏幕长宽小到一定程度，得出来的窗口反而会超出屏幕
        scr_height = min(max(cls.min_scr_height, scr_height), cls.max_scr_height)
        scr_width = min(max(cls.min_scr_width, scr_width), cls.max_scr_width)

        win_height = cls.calc_interpolation(scr_height, cls.max_scr_height, cls.min_scr_height, cls.max_win_height,
                                            cls.min_win_height)
        win_width = cls.calc_interpolation(scr_width, cls.max_scr_width, cls.min_scr_width, cls.max_win_width,
                                           cls.min_win_width)
        return int(win_width), int(win_height)

    @classmethod
    def transferred_password(cls):
        tmp = ""
        for i in cls.password:
            tmp += "\\" + i
        return tmp

    @classmethod
    def get_password(cls):
        """
        获取用户密码并存储
        """
        cls.password = ""
        win = Password()
        win.exec_()
        cls.password = win.password
        return cls.password

    @classmethod
    def check_update_version(cls, ver1, ver2):
        res1 = re.findall("\d+", ver1)
        res2 = re.findall("\d+", ver2)
        if res1 and res2:
            v1 = tuple(int(i) for i in res1)
            v2 = tuple(int(i) for i in res2)
            if v2 > v1:
                return True

        return False

    @classmethod
    def add_tmp_widget(cls, self, widget):
        self.group_custom = QGroupBox(widget)
        size_policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.group_custom.setSizePolicy(size_policy)

        vbox = QVBoxLayout(self.group_custom)
        vbox.setContentsMargins(0, 0, 0, 0)
        self.tmp_label = QLabel("程序规划中，稍后添加……")
        self.tmp_label.setAlignment(Qt.AlignCenter)

        vbox.addWidget(self.tmp_label)

        widget.layout().addWidget(self.group_custom)

    @classmethod
    def make_global_config_dir(cls):
        """
        创建配置目录
        """
        if not os.path.exists(cls.config_path):
            os.makedirs(cls.config_path)

    @classmethod
    def get_desktop_path(cls):
        home = os.path.expanduser('~')
        desktop = os.path.join(home, 'Desktop')
        if not os.path.isdir(desktop):
            desktop = os.path.join(home, '桌面')
        if platform.system() == 'Windows' and not os.path.isdir(desktop):
            desktop = os.path.join(os.getenv('USERPROFILE', home), 'Desktop')
        if not os.path.isdir(desktop):
            desktop = home
        return desktop

    @classmethod
    def ensure_password(cls, pre_password=""):
        # 获取用户密码
        gsc = get_app().config_manager['global']
        gl_dict = gsc
        is_write = False

        if pre_password:
            password = pre_password
            gl_dict["save_password"] = True
            gl_dict["password"] = pre_password
            is_write = True
        else:
            password = gl_dict.get_prop("password")  # 先尝试配置文件里有没有

        if password:
            if Password.verify_password(password):
                cls.password = password

        # 然后再弹窗获取
        if not cls.password:
            password = cls.get_password()
            if not password:
                sys.exit(cls.app.exit())

            cls.password = password

            # 自动保存密码
            if gl_dict.get_prop("save_password") is not False:
                gl_dict["password"] = password
                is_write = True

        if gl_dict["password"] != "" and gl_dict.get_prop("save_password", default=False) is False:
            gl_dict["password"] = ""
            is_write = True

        if is_write:
            gsc.save_config()

    @classmethod
    def not_save_password(cls):
        gsc = get_app().config_manager['global']
        gsc["save_password"] = False
        gsc["password"] = ""
        gsc.save_config()

    @classmethod
    def create_dir(cls, path):
        if not os.path.exists(path):
            args = [Command.create_dir, cls.password, path]
            return cls.shell_run_cmd(args)[0] == 0
        return True

    @classmethod
    def open_dir(cls, path: str):
        if not os.path.exists(path):
            cls.create_dir(path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    @classmethod
    def get_all_themes(cls):
        cls.themes = []
        for theme in os.listdir(cls.themes_path):
            path = f"{cls.themes_path}/{theme}"
            if os.path.isfile(path):
                info = os.path.splitext(theme)
                if info[1] == ".qss":
                    cls.themes.append(info[0])

    @classmethod
    def find_process(cls, name: str):
        pids = psutil.pids()
        for pid in pids:
            try:
                process = psutil.Process(pid)
                if process.name() == name:
                    print(process.name())
                    return True
            except Exception as e:
                print(e)
                continue
        return False

    @classmethod
    def kill_aria2c(cls):
        """
        强制结束aria2c的下载进程
        """
        aria2c = "aria2c"
        if cls.find_process(aria2c):
            if platform.system() == 'Windows':
                os.system('taskkill /IM aria2c.exe /F')
            else:
                os.system('killall -e -I aria2c')

    @classmethod
    def kill_apt(cls):
        """
        强制结束终端下载进程 (仅在Linux上)
        """
        if platform.system() != 'Windows':
            apt = "apt-get"
            if cls.find_process(apt):
                cmd = """
                echo "${SUDO_PASSWORD}" | sudo -S killall -e -I apt-get
                """
                cls.shell_run_cmd([cmd])

    @classmethod
    def sudo_kill(cls, pid, sig):
        """ (仅在Linux上)
        """
        if platform.system() != 'Windows':
            cmd = """
            echo "${SUDO_PASSWORD}" | sudo -S kill -$0 $1
            """
            args = [cmd, str(int(sig)), str(pid)]
            cls.shell_run_cmd(args)
        else:
            # Windows上使用taskkill
            os.system(f'taskkill /PID {pid} /F')


    @classmethod
    def popen(cls, args, inputs=None, is_shell=False, env=None):

        if not env:
            env = os.environ.copy()
        env["SUDO_PASSWORD"] = Utils.password

        if "LD_LIBRARY_PATH" in env:
            env.pop("LD_LIBRARY_PATH")

        if is_shell:
            if platform.system() == 'Windows':
                proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.PIPE,
                                        shell=True, env=env)
            else:
                proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.PIPE,
                                        shell=True, executable="/bin/bash", env=env)  # start_new_session=True
        else:
            proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.PIPE,
                                    env=env)

        if inputs is not None:
            out_err = proc.communicate(inputs, 60)
        else:
            out_err = proc.communicate()

        out_err = list(out_err)
        for i, std in enumerate(out_err):
            if std is not None:
                std = std.decode('utf-8', errors="ignore")
                # 去掉最后一个换行
                std: str
                if std.endswith("\r\n"):
                    std = std[:-2]
                elif std.endswith("\n"):
                    std = std[:-1]
                out_err[i] = std

        if proc.returncode != 0 and out_err[1]:  # out_err[0] and
            print("返回值不为1的代码:\n", args if isinstance(args, str) else args[0], "\n", "*" * 20, "\n返回内容:\n",
                  [proc.returncode, *out_err])

        return proc.returncode, out_err[0], out_err[1]

    @classmethod
    def shell_run_cmd(cls, args, sudo=True, env=None):
        """
        shell = True
        底层执行：
        bash -c "string  123"
        传入的列表，第一个字符串作为 shell 要执行的命令参数，其他的作为参数传递进入，以 $0 做位置参数
        传入字符串，直接作为整个字符串
        """

        # 如果使用sudo 但没有加 -S 或 --stdin，就卡住，所以判断一下

        if not isinstance(args, (str, list, tuple)):
            print("特殊命令格式：", args)
        else:
            t_args = args
            if isinstance(args, (list, tuple)):
                t_args = args[0]

            pos = t_args.find("sudo")
            if pos != -1:
                res = re.search(r"sudo[^&|;]+(-S|--stdin)\s*", t_args, re.I)
                re_pos = -1
                if res:
                    re_pos = res.span()[0]
                if pos != re_pos or re_pos == -1:
                    print("v" * 30)
                    print(t_args)
                    print("sudo 没有包含 标准输入，存在潜在风险")
                    print("^" * 30)

        inputs = None
        # 填充sudo的环境变量，在代码中直接使用
        if sudo:
            inputs = Utils.password.encode()

        return cls.popen(args, inputs=inputs, is_shell=True, env=env)

    @classmethod
    def proc_run_cmd(cls, args, env=None):
        # 这种不经过shell调用
        # 比如独立的程序，或者是某个独立调用的脚本
        return cls.popen(args, env)

    @classmethod
    def copy_env(cls):
        env = os.environ.copy()
        if "LD_LIBRARY_PATH" in env:
            env.pop("LD_LIBRARY_PATH")
        return env

    @classmethod
    def del_eset_hosts(cls):
        res = cls.shell_run_cmd(["""echo "$SUDO_PASSWORD" | sudo -S sed -i '/download.eset.com/d' /etc/hosts"""])
        if res[0] != 0:
            print(f"code:{res[0]}, stdout: {res[1]}, stderr: {res[2]}")

    @classmethod
    def stop_apt_proxy(cls):
        cmd = r"""
        echo "$SUDO_PASSWORD" | sudo -S ls >/dev/null
        echo 'Acquire::https::proxy "https://127.127.127.111:1111";' | sudo tee /etc/apt/apt.conf
        """
        cls.shell_run_cmd([cmd])

    @classmethod
    def check_hostname_in_hosts(cls):
        # 有时候系统会因着 hosts 中的 127.0.1.1 后面的名字 与 hostname 名字不一致 导致运行 sudo 特别卡，给替换成一样的
        if os.path.isfile("/etc/hosts"):
            cmd = r"""t_name=$(hostname)
            grep -P "127.0.1.1\s$t_name$" /etc/hosts &>/dev/null || ( echo "$SUDO_PASSWORD" |sudo -S sed -ri "1,3s/(127.0.1.1\s+)(.*)/\1$t_name/g" /etc/hosts )"""
            cls.shell_run_cmd([cmd])

    @classmethod
    def get_preset(cls, id_):
        preset_get = PresetDict.get(id_)
        if preset_get:
            return preset_get()
        else:
            raise RuntimeError(f"尚未添加{id_}的预设路径获取支持")

    # 开机自启动程序，目前只添加本用户的，并不支持添加 root的，所以下面没有用 sudo
    @classmethod
    def user_auto_start(cls, user, exec, show_name, is_add="is_add"):
        if platform.system() == 'Windows':
            return

        cmd = rf"""
user_home=$(eval echo ~{user})
if [ "{is_add}" == "is_add" ] ;then
[ ! -e "$user_home/.config/autostart" ] && mkdir -p "$user_home/.config/autostart"
echo '[Desktop Entry]
Type=Application
Exec={exec}
X-GNOME-Autostart-enabled=true
NoDisplay=false
Hidden=false
Name={show_name}
Comment=bohe
X-GNOME-Autostart-Delay=3' | tee "$user_home/.config/autostart/{show_name}.desktop"
else
    rm -f "$user_home/.config/autostart/{show_name}.desktop" &>/dev/null
fi
        """
        cls.shell_run_cmd(cmd)

    @classmethod
    def user_auto_login(cls, user_name, is_add="is_add"):
        if platform.system() == 'Windows':
            return

        cmd = r"""
        username=$0
        echo "$SUDO_PASSWORD" | sudo -S ls >/dev/null
        if [ "$1" == "is_add" ] ;then
            [ -e "/etc/lightdm/lightdm.conf" ] && sudo sed -i '/autologin-user/d' /etc/lightdm/lightdm.conf
            [ ! -e "/etc/lightdm/lightdm.conf" ] && echo -e '[Seat:*]' | sudo tee -a "/etc/lightdm/lightdm.conf"
            sudo sed -ri '$a'"autologin-user=${username}" /etc/lightdm/lightdm.conf > /dev/null
        else
            [ -e "/etc/lightdm/lightdm.conf" ] && sudo sed -i '/autologin-user/d' /etc/lightdm/lightdm.conf
        fi
        """
        cls.shell_run_cmd([cmd, user_name, is_add])

    @classmethod
    def is_has_old_kernel(cls):
        # 当前使用内核 与 boot内核 不一样，就是有旧内核， 不然 就从所有内核中排除当前内核，如果有值也说明有 旧内核
        cmd = """
        active_kernel=$(uname -r |grep -Eo [0-9.]+-[0-9]+)
        boot_kernel=$(ls -l /boot/initrd.img 2>/dev/null|grep -Eo [0-9.]+-[0-9]+)
        test "$active_kernel" != "$boot_kernel" && exit 0
        old_kernel=$(dpkg --get-selections | grep -P "linux-(headers|image|modules|modules-extra)-([0-9.-]+)" |grep -v -e $active_kernel -e $boot_kernel |awk '{print $1}')
        test "$old_kernel" != ""
        """
        return cls.shell_run_cmd(cmd)[0] == 0

    @classmethod
    def set_reboot_del_old_kernel(cls, **kwargs):
        cls.user_auto_login(getpass.getuser())
        software_exec = os.path.join(cls.software_path, '薄荷', '薄荷')
        cls.user_auto_start(getpass.getuser(), f'gnome-terminal -- bash -c "{software_exec} --clear-kernel"',
                            "bohe")

    @classmethod
    def clear_old_kernel_later(cls):
        cls.user_auto_login(getpass.getuser(), is_add="del")
        cls.user_auto_start(getpass.getuser(), "", "bohe", is_add="del")

    @classmethod
    def clear_old_kernel(cls, **kwargs):
        # 默认是等待，只有传入 false 才不等待
        wait = "--wait"
        if kwargs.get("is_wait") is False:
            wait = ""

        cmd = f"gnome-terminal {wait} -- {cls.plugins_path}/删除旧内核.sh"
        cls.shell_run_cmd(cmd)

    @classmethod
    def bleach_clear(cls, **kwargs):
        # 在脚本中控制重启、关机
        exit_flag = kwargs.get("exit_flag", "0")

        # 默认是等待，只有传入 false 才不等待
        wait = "--wait"
        if kwargs.get("is_wait") is False:
            wait = ""

        env = cls.copy_env()
        env["BH_exit_flag"] = str(exit_flag)
        cmd = f"gnome-terminal {wait} -- {cls.plugins_path}/清理系统.sh"
        cls.shell_run_cmd(cmd, env=env)

    @classmethod
    def show_window_pre(cls):
        if cls.args.clear_kernel:
            cls.clear_old_kernel(is_wait=True)
            cls.clear_old_kernel_later()
            Message.reboot("清理内核完成！", cb_text="自动使用小扫把清理系统", callback=cls.bleach_clear, flag=7)

        if platform.system() != 'Windows':
            cls.del_env_proxy()
            Utils.get_lsb_release()
            Utils.check_hostname_in_hosts()
        Utils.create_dir(Utils.plugins_path)
        Utils.kill_aria2c()

    @classmethod
    def exit_window_pre(cls):
        Utils.kill_aria2c()
        Utils.del_eset_hosts()
        Utils.stop_apt_proxy()

    @classmethod
    def get_lsb_release(cls):
        # Linuxmint-20  小版本号去掉了
        cmd = r" lsb_release -ir |awk -F: '{print $2}' |awk '{print $1}'| awk -F. '{print $1}' |sed 'N; s#\n#-#' "
        rc, out, err = cls.shell_run_cmd(cmd)
        if out:
            cls.lsb_version = out

    @classmethod
    def del_env_proxy(cls):
        if platform.system() == 'Windows':
            return

        keys = [
            "no_proxy",
            "ftp_proxy",
            "https_proxy",
            "NO_PROXY",
            "FTP_PROXY",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "http_proxy",
            "ALL_PROXY",
            "all_proxy",
        ]
        cls.shell_run_cmd("gsettings set org.gnome.system.proxy mode 'none'")
        for k in keys:
            try:
                _ = os.environ.pop(k)
            except Exception:
                pass


if __name__ == "__main__":
    pass
