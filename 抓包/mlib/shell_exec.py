import re
import subprocess
import typing
import platform
import shutil
import os

from mlib.file_tool import StringUtils
from mlib.loginfo import get_logger_safe
from utils import Utils

LOG = get_logger_safe('ShellExec')


class ShellExec:
    log = LOG

    @classmethod
    def exec(cls, cmd: typing.Union[str,list,tuple], sudo: bool = False, env=None):
        """
        执行一条shell命令
        :param cmd: 命令字符串
        :param sudo: 是否使用sudo (仅在Linux上支持)
        :param env: 环境
        :return:
        """
        if sudo and platform.system() != 'Windows':
            if isinstance(cmd, str):
                cmd = f'sudo -S {cmd}'
            else:
                cmd = ('sudo', '-S', *cmd)
        LOG.debug("ShellExec.exec('{}')".format(cmd))
        
        # 根据平台选择shell
        popen_kwargs = {
            'stdout': subprocess.PIPE,
            'stderr': subprocess.PIPE,
            'stdin': subprocess.PIPE,
            'shell': True,
            'env': env
        }
        
        # 在非Windows平台上使用bash
        if platform.system() != 'Windows':
            popen_kwargs['executable'] = "/bin/bash"
        
        proc = subprocess.Popen(cmd, **popen_kwargs)
        passwd = Utils.password.encode() if (sudo and platform.system() != 'Windows') else None
        out_err = proc.communicate(passwd)
        out_err = list(out_err)
        for i, std in enumerate(out_err):
            if std is not None:
                std = std.decode('utf-8')
                std = std.rstrip('\r\n')  # 去掉最后一个换行
            out_err[i] = std

        returncode = proc.returncode
        if returncode != 0 and (out_err[0] or out_err[1]):
            err = [f"ShellExec.exec('{cmd}')返回值不为0，错误输出："]
            err.append(f'returncode:{returncode}')
            if out_err[0]:
                err.append('stdout:')
                err.append(out_err[0])
            if out_err[1]:
                if not ("/tmp/version.json" in out_err[1] or "freedownload" in out_err[1]):
                    err.append('stderr:')
                    err.append(out_err[1])
            LOG.error('\n'.join(err))
        return proc.returncode, out_err[0], out_err[1]

    @classmethod
    def sudo_exec(cls, cmd: typing.Union[str,list,tuple], env=None):
        """
        使用sudo权限执行命令，相当于ShellExec.exec(cmd, sudo=True,...)
        :param cmd: 命令字符串
        :param env: 环境
        :return:
        """
        return cls.exec(cmd, sudo=True, env=env)

    @classmethod
    def call(cls, cmd: typing.Union[str,list,tuple], sudo: bool = False, env=None):
        _,out ,_= cls.exec(cmd, sudo, env)
        return out

    @classmethod
    def popen(cls, cmd: typing.Union[str,list,tuple], sudo: bool = False, env=None):
        """
        执行命令并立即返回进程对象
        :param cmd: 命令字符串
        :param sudo: 是否使用sudo (仅在Linux上支持)
        :param env: 环境
        :return:
        """
        if sudo and platform.system() != 'Windows':
            if isinstance(cmd, str):
                cmd = f'sudo -S {cmd}'
            else:
                cmd = ('sudo','-S', *cmd)
        LOG.debug("ShellExec.popen('{}')".format(cmd))
        
        # 根据平台选择shell
        popen_kwargs = {
            'stdout': subprocess.PIPE,
            'stderr': subprocess.PIPE,
            'stdin': subprocess.PIPE,
            'shell': True,
            'env': env
        }
        
        # 在非Windows平台上使用bash
        if platform.system() != 'Windows':
            popen_kwargs['executable'] = "/bin/bash"
        
        proc = subprocess.Popen(cmd, **popen_kwargs)
        if sudo and platform.system() != 'Windows':
            passwd = Utils.password.encode()
            proc._stdin_write(passwd)
        return proc

    @classmethod
    def sudo_popen(cls, cmd: typing.Union[str,list,tuple], env=None):
        """
        使用sudo权限执行命令，相当于ShellExec.popen(cmd, sudo=True,...)
        :param cmd: 命令字符串
        :param env: 环境
        :return:
        """
        return cls.popen(cmd, sudo=True, env=env)

    @classmethod
    def cp(cls, src, dst):
        """
        复制文件或目录
        :param src: 源文件/目录
        :param dst: 目标文件/目录
        """
        if platform.system() == 'Windows':
            try:
                if os.path.isdir(src):
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                else:
                    shutil.copy2(src, dst)
            except Exception as e:
                LOG.error(f"cp {src} {dst} failed: {e}")
        else:
            cls.sudo_exec(f'cp -rf {src} {dst} &> /dev/null')

    @classmethod
    def rm(cls, src):
        """
        删除文件或目录
        :param src: 要删除的文件/目录
        """
        if platform.system() == 'Windows':
            try:
                if os.path.isdir(src):
                    shutil.rmtree(src)
                else:
                    os.remove(src)
            except Exception as e:
                LOG.error(f"rm {src} failed: {e}")
        else:
            cls.sudo_exec(f'rm -rf {src} &> /dev/null')

    @classmethod
    def mv(cls, src, dst):
        """
        移动或重命名文件/目录
        :param src: 源文件/目录
        :param dst: 目标文件/目录
        """
        if platform.system() == 'Windows':
            try:
                shutil.move(src, dst)
            except Exception as e:
                LOG.error(f"mv {src} {dst} failed: {e}")
        else:
            cls.sudo_exec(f'mv -f {src} {dst} &> /dev/null')

    @classmethod
    def chown(cls, username, target):
        """
        修改文件或目录的所有者 (仅在Linux上支持)
        :param username: 新的所有者用户名
        :param target: 处理的目录或文件
        :return:
        """
        if platform.system() != 'Windows':
            cls.sudo_exec(f'chown -R {username} "{target}" &> /dev/null')
        else:
            LOG.warning(f"chown is not supported on Windows")

    @classmethod
    def chmod(cls, target, authority):
        """
        修改文件或者目录的访问权限 (仅在Linux上支持)
        :param target: 处理的目录或文件
        :param authority: 权限参数 777... u+x...
        :return:
        """
        if platform.system() != 'Windows':
            cls.sudo_exec(f'chmod -R {authority} "{target}" &> /dev/null')
        else:
            LOG.warning(f"chmod is not supported on Windows")


if __name__ == "__main__":

    Utils.password = ' '
    if platform.system() != 'Windows':
        print(ShellExec.call("uname -n").splitlines()[0].strip())
    else:
        print("Running on Windows")