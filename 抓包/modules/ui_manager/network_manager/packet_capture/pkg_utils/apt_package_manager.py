import getpass
import os
import typing

from mlib import get_app
from mlib.loginfo import get_logger_safe
from mlib.shell_exec import ShellExec
from modules.ui_manager.network_manager.packet_capture.pkg_utils import AbstractPackageManagement
from utils import Utils

LOG = get_logger_safe('pkg_utils')


class AptPackageManager(AbstractPackageManagement):
    def is_installed(self, package: str) -> bool:
        env = os.environ
        if env.get ("LD_LIBRARY_PATH") is None:
            env["LD_LIBRARY_PATH"] = "/lib/x86_64-linux-gnu"
        else:
            env["LD_LIBRARY_PATH"] += ":/lib/x86_64-linux-gnu"

        result = ShellExec.exec(f'apt list -i {package}', env=env)

        return bool(package in result[1])  # re.search(fr"\b{package}\b", result[1]) is not None

    def update_list(self):
        LOG.debug("更新apt软件源")
        _, result, _ = ShellExec.sudo_exec("apt update -y")
        LOG.debug("更新apt软件源结果：%s" % result)

    def download(self, packages: typing.Union[typing.List[str], str], dst: str) -> typing.Tuple[bool, typing.List[str]]:
        self._clear_archives_dir()

        download_packages = self._filter_uninstalled_packages(packages)
        if download_packages:
            _packages = ' '.join(download_packages)
            exit_code, out, err = ShellExec.sudo_exec(f"apt install {_packages} -d -y")

            if exit_code != 0:
                s_code = f'apt install {_packages} error-code: {exit_code}'
                s_stdout = f'apt install {_packages} error-stdout: {out}'
                s_stderr = f'apt install {_packages} error-stderr: {err}'
                LOG.error(s_code)
                LOG.error(s_stdout)
                LOG.error(s_stderr)
                raise RuntimeError('\n'.join((s_code, s_stdout, s_stderr)))
            else:
                username = getpass.getuser()
                abspath = self._touch_dir(dst)
                ShellExec.sudo_exec(f"mv -f /var/cache/apt/archives/*.deb '{abspath}'")
                ShellExec.sudo_exec(f"chown -R {username} '{abspath}'")
                ShellExec.sudo_exec(f"chmod -R 700 '{abspath}'")
        return True, download_packages

    def fix_broken(self):
        ShellExec.sudo_exec("apt --fix-broken install -y")

    def _touch_dir(self, path):
        result = os.path.abspath(path)
        if not os.path.isdir(result):
            ShellExec.sudo_exec(f"mkdir -p '{result}'")
        return result

    def _filter_uninstalled_packages(self, packages):
        result = []
        for package in packages.split():
            if not self.is_installed(package):
                result.append(package)
        return result

    def _clear_archives_dir(self):
        ShellExec.sudo_exec(f"rm -f /var/cache/apt/archives/*.deb")

    def contain_packages(self, packages):
        result = []
        for package in packages:
            _result = ShellExec.exec(f'apt list {package}')
            if package not in _result[1]:
                result.append(package)
        return result


class AptUtils:
    _apt_conf_path = "/etc/apt/apt.conf"
    _apt_conf_backups_path = "/etc/apt/apt.conf.backups"
    _proxies = {"http": "", "https": ""}

    @classmethod
    def create_apt_conf(cls):
        """
        创建apt的代理设置
        """
        gsc = get_app().config_manager.get_config('global')
        ip_b = gsc.get_prop('proxy.ip')
        ip_port = gsc.get_prop('proxy.port')

        _create_apt_config = False
        if os.path.exists(cls._apt_conf_path):
            with open(cls._apt_conf_path, "r") as fd:
                conf = fd.read()
                if conf.find(ip_b) == -1 or conf.find(str(ip_port)) == -1:
                    _create_apt_config = True
        else:
            _create_apt_config = True

        if _create_apt_config:
            proxy = f"http://{ip_b}:{ip_port}"
            conf = f"""\
Acquire::http::proxy \"{proxy}\";
Acquire::https::proxy \"{proxy}\";"""
            tmp_conf = "/tmp/apt.conf"
            cls._create_tmp_file(tmp_conf, cls._apt_conf_path, conf)

    @classmethod
    def remove_apt_conf(cls):
        if os.path.exists(cls._apt_conf_path):
            command = f"rm {cls._apt_conf_path}"
            ShellExec.sudo_exec(command)

    @classmethod
    def backups_apt_conf(cls):
        if os.path.exists(cls._apt_conf_path):
            ShellExec.cp(cls._apt_conf_path, cls._apt_conf_backups_path)

    @classmethod
    def restore_apt_conf(cls):
        if os.path.exists(cls._apt_conf_backups_path):
            if os.path.exists(cls._apt_conf_path):
                ShellExec.rm(cls._apt_conf_path)
            ShellExec.cp(cls._apt_conf_backups_path, cls._apt_conf_path)

    @classmethod
    def _create_tmp_file(cls, tmp_path, dst_path, data):
        with open(tmp_path, "w") as fd:
            fd.write(data)

        command = f'mv {tmp_path} {dst_path}'
        ShellExec.sudo_exec(command)


if __name__ == '__main__':
    Utils.password = ' '
    apt = AptPackageManager()
    desktop = Utils.get_desktop_path()
    test_dir = os.path.join(desktop, 'apt-download-test')
    apt.download('blender', test_dir)
