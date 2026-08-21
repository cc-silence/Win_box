import enum
import os
import shutil
import tempfile
from abc import abstractmethod

from mlib.file_tool import scan_directory
from mlib.shell_exec import ShellExec
from mlib.ssh_utils import SSHClientWarp


class AbstractWorkDir:
    def __init__(self, local_dir, remote_dir, ssh_warp, use_subdir=False):
        self._local_dir = local_dir
        self._remote_dir = remote_dir
        self._ssh_warp: SSHClientWarp = ssh_warp
        self._use_subdir = use_subdir
        self._init_dir()

    @property
    def ssh_warp(self):
        return self._ssh_warp

    @property
    def local_dir(self):
        return self._local_dir.rstrip('/')

    @property
    def remote_dir(self):
        return self._remote_dir.rstrip('/')

    @property
    def use_subdir(self):
        return self._use_subdir

    def sync_dir(self):
        """
        同步远程路由器的文件到本地
        子类可以选择性实现sync_dir
        :return:
        """
        pass

    @abstractmethod
    def put_bytes(self, bytes_data, filename) -> str:
        pass

    @abstractmethod
    def put(self, local, filename=None):
        pass

    @abstractmethod
    def destroy(self):
        pass

    @abstractmethod
    def destroy_files(self):
        pass

    def files(self, file_types=()):
        return scan_directory(self.local_dir, file_types=file_types)

    @abstractmethod
    def _init_dir(self):
        raise NotImplementedError


class FSWorkDir(AbstractWorkDir):
    def put_bytes(self, bytes_data, filename):
        filepath = os.path.join(self.local_dir, filename)
        with open(filepath, 'wb') as file:
            file.write(bytes_data)
        return filepath

    def put(self, local, filename=None):
        if not filename:
            filename = os.path.basename(local)
        filepath = os.path.join(self.local_dir, filename)
        ShellExec.cp(local, filepath)
        return filepath

    def destroy(self):
        ShellExec.rm(self.local_dir)

    def destroy_files(self):
        ShellExec.rm(f'{self.local_dir}/*')

    def _init_dir(self):
        if self.use_subdir:
            self._local_dir = tempfile.mktemp(dir=self.local_dir)
            name = os.path.basename(self._local_dir)
            remote_dir = self.remote_dir.rstrip('/')
            self._remote_dir = f'{remote_dir}/{name}'
            os.makedirs(self._remote_dir, exist_ok=True)


class NFSWorkDir(FSWorkDir):
    pass


class SSHWorkDir(AbstractWorkDir):
    def __init__(self, local_dir, remote_dir, ssh_warp, use_subdir=False):
        super().__init__(local_dir, remote_dir, ssh_warp, use_subdir)
        self._sftp = self.ssh_warp.open_sftp()

    @property
    def sftp(self):
        return self._sftp

    def put_bytes(self, bytes_data, filename):
        filepath = os.path.join(self.remote_dir, filename)
        self.sftp.put_bytes(bytes_data, filepath)
        return filepath

    def put(self, local, filename=None):
        if not filename:
            filename = os.path.basename(local)
        filepath = os.path.join(self.remote_dir, filename)
        self.sftp.put(local, filepath)
        return filepath

    def sync_dir(self):
        sftp = self.ssh_warp.open_sftp()
        sftp.get(self.remote_dir, self.local_dir, merge=True)

    def destroy(self):
        ssh_warp = self.ssh_warp
        ShellExec.rm(self.local_dir)
        ssh_warp.path.remove(self.remote_dir)

    def destroy_files(self):
        ssh_warp = self.ssh_warp
        ShellExec.rm(f'{self.local_dir}/*')
        ssh_warp.path.remove(f'{self.remote_dir}/*')

    def _init_dir(self):
        if self.use_subdir:
            self._remote_dir = self.ssh_warp.tmp.mk_tmp(self.remote_dir)
            name = os.path.basename(self._remote_dir)
            local_dir = self.local_dir.rstrip('/')
            self._local_dir = f'{local_dir}/{name}'


class WorkDirFactory:
    __instance = None
    __init = False

    def __new__(cls, *args, **kwargs):
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self):
        if type(self).__init:
            return
        type(self).__init = True

    class WorkDirType(enum.IntEnum):
        FS = enum.auto()
        NFS = enum.auto()
        SSH = enum.auto()

    FS = WorkDirType.FS
    NFS = WorkDirType.NFS
    SSH = WorkDirType.SSH

    def create(self, local_dir, remote_dir, ssh_warp, type_, use_subdir=False):
        if type_ == WorkDirFactory.FS:
            return FSWorkDir(local_dir, remote_dir, ssh_warp, use_subdir=use_subdir)
        elif type_ == WorkDirFactory.NFS:
            return NFSWorkDir(local_dir, remote_dir, ssh_warp, use_subdir=use_subdir)
        elif type_ == WorkDirFactory.SSH:
            return SSHWorkDir(local_dir, remote_dir, ssh_warp, use_subdir=use_subdir)
        else:
            name = type(self).__name__
            raise TypeError(f"{name} arg type_ not {type_}")

    @staticmethod
    def auto_type(use_nfs):
        return WorkDirFactory.NFS if use_nfs else WorkDirFactory.SSH
