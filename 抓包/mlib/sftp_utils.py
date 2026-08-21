import io
import os
import stat
import threading
import traceback

import paramiko

from mlib.threading_utils import MutexContextManager, mutex_function


def get_file_type(st):
    ks = None
    if st and st.st_mode is not None:
        kind = stat.S_IFMT(st.st_mode)
        if kind == stat.S_IFIFO:  # 先进先出
            ks = "p"
        elif kind == stat.S_IFCHR:  # 字符设备
            ks = "c"
        elif kind == stat.S_IFDIR:  # 目录
            ks = "d"
        elif kind == stat.S_IFBLK:  # 块设备
            ks = "b"
        elif kind == stat.S_IFREG:  # 普通文件
            ks = "-"
        elif kind == stat.S_IFLNK:  # 符号链接
            ks = "l"
        elif kind == stat.S_IFSOCK:  # 套接字
            ks = "s"
        # elif kind == stat.S_IFDOOR:  # 门
        # elif kind == stat.S_IFPORT:  # 事件端口
        # elif kind == stat.S_IFWHT:  # 白输出
        else:
            ks = "?"
    return ks


def _sftp_put(sftp_client: paramiko.SFTPClient,
              local_path, remote_path,
              merge=False,
              put_pre=None, put_post=None,
              callback=None, stop_event=None):
    if stop_event is not None and not stop_event.is_set():
        # 触发停止事件
        return
    lst = None
    lks = None
    rst = None
    rks = None
    try:
        lst = os.stat(local_path)
        lks = get_file_type(lst)
    except FileNotFoundError:
        pass
    try:
        rst = sftp_client.stat(remote_path)
        rks = get_file_type(rst)
    except FileNotFoundError:
        pass

    # if
    if lks == 'd':  # 本地是目录
        if rks is None:  # 远端文件或目录不存在
            # print(f'mkdir --> {remote_path}')
            sftp_client.mkdir(remote_path)
        elif rks == 'd':  # 远端是目录
            local_name = os.path.basename(local_path)
            remote_name = os.path.basename(remote_path)
            if not merge or (merge and (local_name != remote_name)):
                temp_path = os.path.join(remote_path, local_name)
            else:
                temp_path = remote_path
            # print(f'{remote_path} --> {temp_path}')
            try:
                sftp_client.stat(temp_path)
            except FileNotFoundError:
                sftp_client.mkdir(temp_path)
            remote_path = temp_path
        elif rks == '-':  # 远端是文件
            raise IsADirectoryError
        for filename in os.listdir(local_path):
            local_file = os.path.join(local_path, filename)
            _sftp_put(sftp_client, local_file, remote_path)
    elif lks == '-':  # 本地是文件
        if rks == 'd':
            remote_path = os.path.join(remote_path, os.path.basename(local_path))
        # print(f'{local_path} --> {remote_path}')
        if put_pre is not None:  # 上传前
            put_pre(local_path, remote_path, lst)

        sftp_client.put(local_path, remote_path, callback=callback)

        if put_post is not None:  # 上传后
            put_post(local_path, remote_path, lst)


def _sftp_get(sftp_client: paramiko.SFTPClient,
              remote_path, local_path,
              merge=False,
              get_pre=None, get_post=None,
              callback=None, stop_event=None):
    if stop_event is not None and not stop_event.is_set():
        # 触发停止事件
        return
    lst = None
    lks = None
    rst = None
    rks = None
    try:
        lst = os.stat(local_path)
        lks = get_file_type(lst)
    except FileNotFoundError:
        pass
    try:
        rst = sftp_client.stat(remote_path)
        rks = get_file_type(rst)
    except FileNotFoundError:
        pass

    if rks == 'd':  # 远端是目录
        if lks is None:  # 远端文件或目录不存在
            # print(f'mkdir --> {local_path}')
            # 创建不存在的本地
            os.makedirs(local_path)
        elif lks == 'd':  # 本地是目录
            local_name = os.path.basename(local_path)
            remote_name = os.path.basename(remote_path)

            # 如果merge则本地路径和远端路径相同时直接覆盖，否则在文件夹内继续创建
            if not merge or (merge and (local_name != remote_name)):
                temp_path = os.path.join(local_path, remote_name)
            else:  # merge但是本地和远端的路径不相同
                temp_path = local_path
            # print(f'{local_path} --> {temp_path}')
            if not os.path.isdir(temp_path):  # 如果本地目录不存在则创建
                os.makedirs(temp_path)
            local_path = temp_path
        elif lks == '-':  # 本地是文件
            raise IsADirectoryError
        for filename in sftp_client.listdir(remote_path):
            remote_file = os.path.join(remote_path, filename)
            _sftp_get(sftp_client, remote_file, local_path)
    elif rks == '-':  # 远端是文件
        if lks == 'd':
            local_path = os.path.join(local_path, os.path.basename(remote_path))
        # print(f'{remote_path} --> {local_path}')
        if get_pre is not None:  # 下载前
            get_pre(remote_path, local_path, rst)

        sftp_client.get(remote_path, local_path, callback=callback)

        if get_post is not None:  # 下载后
            get_post(remote_path, local_path, rst)


def sftp_put(sftp_client: paramiko.SFTPClient,
             local_path, remote_path,
             merge=False,
             put_pre=None, put_post=None,
             callback=None, stop_event=None):
    """
    从本地是上传文件到远端
    :param sftp_client:  sftp客户端包装
    :param local_path:  本地要复制的路径
    :param remote_path:  远端目标路径
    :param merge:  是否替换或合并文件和文件夹
    :param put_pre:  # 上传每个文件前回调 put_pre(local_path, remote_path, file_type)
    :param put_post:  # 上传每个文件后回调 put_post(local_path, remote_path, file_type)
    :param callback:  文件上传中的进度回调 callback(int,int)
    :param stop_event:  # 停止事件
    :return:
    """
    cwd = sftp_client.getcwd()
    if cwd is None:
        sftp_client.chdir('..')
        cwd = sftp_client.getcwd()

    if remote_path and remote_path[0] == '.' and cwd:
        remote_path = os.path.join(cwd, remote_path[1:])

    _sftp_put(sftp_client, local_path, remote_path,
              merge=merge,
              put_pre=put_pre, put_post=put_post,
              callback=callback, stop_event=stop_event)
    if stop_event is not None:
        stop_event.set()


def sftp_get(sftp_client: paramiko.SFTPClient,
             remote_path, local_path,
             merge=False,
             get_pre=None, get_post=None,
             callback=None, stop_event=None):
    """
    从远端下载文件到本地
    :param sftp_client:  sftp客户端包装
    :param remote_path:  远端要复制的文件路径
    :param local_path:  本地目标路径
    :param merge:  是否替换或合并文件和文件夹
    :param get_pre:  下载每个文件前回调 get_pre(remote_path, local_path, file_type)
    :param get_post:  下载每个文件后回调 get_post(remote_path, local_path, file_type)
    :param callback:  文件上传中的进度回调 callback(int,int)
    :param stop_event:  停止事件
    :return:
    """
    cwd = os.getcwd()
    if cwd is None:
        os.chdir('..')
        cwd = os.getcwd()

    if local_path and local_path[0] == '.' and cwd:
        local_path = os.path.join(cwd, local_path[1:])

    _sftp_get(sftp_client,
              remote_path, local_path,
              merge=merge,
              get_pre=get_pre, get_post=get_post,
              callback=callback, stop_event=stop_event)
    if stop_event is not None:
        stop_event.set()


class SFTPWarp(MutexContextManager):
    _sftp_client: paramiko.SFTPClient

    def __init__(self, sftp_client: paramiko.SFTPClient):
        super(SFTPWarp, self).__init__()
        self._sftp_client = sftp_client

    @property
    def sftp_client(self):
        return self._sftp_client

    def get_stream(self, remotepath, stream: io.BytesIO, callback=None, prefetch=True):
        size = self.sftp_client.getfo(remotepath, stream, callback, prefetch)
        stream_size = len(stream.getvalue())

        if stream_size != size:
            raise IOError(
                "size mismatch in get!  {} != {}".format(stream_size, size)
            )

    def put_stream(self, stream: io.BytesIO, remotepath, callback=None, confirm=True):
        file_size = len(stream.getvalue())
        return self.sftp_client.putfo(stream, remotepath, file_size, callback, confirm)

    def get_bytes(self, remotepath: str, callback=None, prefetch=True) -> bytes:
        stream = io.BytesIO()
        self.get_stream(remotepath, stream, callback, prefetch)
        return stream.getvalue()

    def put_bytes(self, byte_data: bytes, remotepath: str, callback=None, prefetch=True):
        stream = io.BytesIO(byte_data)
        stream.seek(0)
        return self.put_stream(stream, remotepath, callback, prefetch)

    # def put_stream(self):
    #     self.sftp_client.get()
    #     pass

    def get(self, remote_path, local_path, merge=False,
            get_pre=None, get_post=None,
            callback=None, stop_event=None):
        """
        从远端下载文件到本地
        :param remote_path:  远端要复制的文件路径
        :param local_path:  本地目标路径
        :param merge:  是否替换或合并文件和文件夹
        :param get_pre:  下载每个文件前回调 get_pre(remote_path, local_path, file_type)
        :param get_post:  下载每个文件后回调 get_post(remote_path, local_path, file_type)
        :param callback:  文件上传中的进度回调 callback(int,int)
        :param stop_event:  停止事件
        :return:
        """
        with self:
            return sftp_get(self.sftp_client,
                            remote_path, local_path, merge=merge,
                            get_pre=get_pre, get_post=get_post,
                            callback=callback, stop_event=stop_event)

    def put(self, local_path, remote_path, merge=False,
            put_pre=None, put_post=None,
            callback=None, stop_event=None):
        """
        从本地是上传文件到远端
        :param local_path:  本地要复制的路径
        :param remote_path:  远端目标路径
        :param merge:  是否替换或合并文件和文件夹
        :param put_pre:  # 上传每个文件前回调 put_pre(local_path, remote_path, file_type)
        :param put_post:  # 上传每个文件后回调 put_post(local_path, remote_path, file_type)
        :param callback:  文件上传中的进度回调 callback(int,int)
        :param stop_event:  # 停止事件
        :return:
        """
        with self:
            return sftp_put(self.sftp_client,
                            local_path, remote_path, merge=merge,
                            put_pre=put_pre, put_post=put_post,
                            callback=callback, stop_event=stop_event)

    def curdir(self):
        with self:
            cwd = self.sftp_client.getcwd()
            if cwd is None:
                self.sftp_client.chdir('.')
                cwd = self.sftp_client.getcwd()
            return cwd

    def chdir(self, path: str):
        with self:
            return self.sftp_client.chdir(path)

    def list_dir(self, path: str):
        with self:
            return self.sftp_client.listdir(path)

    def stat(self, path: str):
        with self:
            return self.sftp_client.stat(path)

    def exist(self, path: str):
        try:
            self.stat(path.rstrip('\n\r'))
        except Exception:
            return False
        return True

    def mkdir(self, path: str, mode=paramiko.common.o777):
        with self:
            return self.sftp_client.mkdir(path, mode=mode)

    def close(self):
        with self:
            self.sftp_client.close()
