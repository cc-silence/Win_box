import os
import platform
import pathlib
import shutil

import chardet

from . import path

__all__ = [
    'get_file_capacity',
    'get_size_capacity',
    'scan_directory_file',
    'scan_directory',
    'unique_filename',
    'convert_path',
    'ShutilUtils',
    'StringUtils',
]

_SIZE_DICT = {'BYTE': 'KB',
              'KB': 'MB',
              'MB': 'GB',
              'GB': 'TB',
              'TB': 'PB',
              'PB': 'EB',
              'EB': 'ZB',
              'ZB': 'YB',
              'YB': 'BB'}

_CAPACITY_FORMAT = {'CAPITAL': lambda capacity: capacity.upper(),
                    'LOWER': lambda capacity: capacity.lower(),
                    'DISPLAY': lambda capacity: path.display_name(capacity.lower()), }


def get_size(size, capacity_type='BYTE', balance_type=()):
    global _SIZE_DICT
    if capacity_type == 'BYTE':
        balance_type.clear()

    if size > 1024:
        balance = size % 1024
        size = int((size - balance) / 1024)
        balance_type.append({capacity_type: balance})
        return get_size(size, _SIZE_DICT[capacity_type])
    elif size:
        return capacity_type, size, balance_type
    else:
        return capacity_type, size, balance_type


def get_file_capacity(path, capacity_format="DISPLAY"):
    """
        返回传入文件字节对应的格式化容量大小
        :param path: str
        :param capacity_format: enum in [‘CAPITAL’, 'LOWER', 'DISPLAY'], default 'DISPLAY'
        :return: str
        """
    global _CAPACITY_FORMAT
    if os.path.isfile(path):
        file_size = os.path.getsize(path)
    else:
        file_size = 0
    if file_size:
        get_type = lambda balance: list(balance.keys())[0]
        get_capacity = (lambda balance: str(balance[get_type(balance)]) +
                                        _CAPACITY_FORMAT[capacity_format](get_type(balance)))
        capacity_type, size, balance_type = get_size(file_size)
        balance_type.reverse()

        balance_str = ','.join(get_capacity(balance) for balance in balance_type)
        return str(size) + _CAPACITY_FORMAT[capacity_format](capacity_type) + ',' + balance_str
    else:
        return f"0{_CAPACITY_FORMAT[capacity_format]('BYTE')}"
        # raise ValueError("%s is 0 Byte!" % file_size)


def get_size_capacity(file_size, capacity_format="DISPLAY"):
    """
    返回传入文件字节对应的格式化容量大小
    :param file_size: int
    :param capacity_format: enum in [‘CAPITAL’, 'LOWER', 'DISPLAY'], default 'DISPLAY'
    :return: str
    """
    global _CAPACITY_FORMAT
    if file_size:
        get_type = lambda balance: list(balance.keys())[0]
        get_capacity = (lambda balance: str(balance[get_type(balance)]) +
                                        _CAPACITY_FORMAT[capacity_format](get_type(balance)))
        capacity_type, size, balance_type = get_size(file_size)
        balance_type.reverse()

        balance_str = ', '.join(get_capacity(balance) for balance in balance_type)
        return str(size) + _CAPACITY_FORMAT[capacity_format](capacity_type) + ', ' + balance_str
    else:
        raise ValueError("%s is 0 Byte!" % file_size)


def scan_directory_file(directory_path, depth=0, *, use_dir=False, use_self=False, excludes=None):
    """

    :param directory_path: 搜索目录
    :type directory_path: str
    :param depth: 搜索深度，0为全部搜索
    :type depth: int
    :return: 当前目录下指定深度所有的文件
    :rtype: list[str]
    搜索返回指定目录下的所有文件
    """
    cur_depth = 0

    backlog_path = [os.path.join(directory_path, file_name) for file_name in os.listdir(directory_path)]
    scan_file_path = []
    outputs = [directory_path] if use_self and use_dir else []

    while backlog_path:
        examine_path = backlog_path.pop()

        # 检测是否需要排除
        if excludes:
            is_continue = False
            for exclude in excludes:
                if examine_path.startswith(exclude):
                    is_continue = True
            if is_continue:
                continue

        if os.path.isdir(examine_path):
            if os.name == 'nt':

                try:
                    backlog_list = os.listdir(examine_path)
                    scan_file_path.append(examine_path)
                    if use_dir:
                        outputs.append(examine_path)
                except Exception:
                    pass
            else:
                scan_file_path.append(examine_path)
                if use_dir:
                    outputs.append(examine_path)
        else:
            outputs.append(os.path.normpath(examine_path))
        if not backlog_path and scan_file_path:
            cur_depth += 1
            if cur_depth == depth:
                break
            for directory_path in scan_file_path:
                try:
                    backlog_list = os.listdir(directory_path)
                    backlog_list = [os.path.join(directory_path, file_name) for file_name in backlog_list]
                    backlog_path.extend(backlog_list)
                except Exception:
                    pass
            scan_file_path.clear()
    return outputs


def scan_directory(directory_path, file_types=(), depth=0, *,
                   use_dir=False, use_self=False, excludes=None):
    """
    :param directory_path: 搜索目录
    :type directory_path: string
    :param file_types: 文件类型，默认为()
    :type file_types: tuple[string]
    :param depth: 搜索深度，0为全部搜索
    :type depth: int
    :return: 当前目录下指定深度所有的文件
    :rtype: list[str]
    搜索返回指定目录下所有指定类型的文件
    """
    file_list = scan_directory_file(directory_path, depth, use_dir=use_dir, use_self=use_self, excludes=excludes)
    file_types = list(file_types)
    for i in range(len(file_types)):
        file_types[i] = file_types[i].lower()
    if not file_types:
        res = file_list
    else:
        res = [file for file in file_list if os.path.isdir(file) or pathlib.Path(file).suffix.lower() in file_types]
    return res


def convert_path(copy_path):
    """
    用于解决Windows操作系统路径长度超过255个字符的文件无法拷贝的问题
    :param copy_path: 文件路径 type: str
    :return: 修改的后的文件路径 type: str
    """
    assert isinstance(copy_path, str), "copy_path is str not %s" % type(copy_path).__name__

    # 针对Windows操作系统做特殊处理
    if platform.system() == "Windows":
        if len(copy_path) > 255:  # 如果路径深度超过windows的最大
            res_path = "\\\\?\\" + copy_path
        else:
            res_path = copy_path
    else:  # 其他操作系统不需要修改
        res_path = copy_path

    return res_path


class StringUtils:
    """
    字符串工具集
    """

    @classmethod
    def decoding_format(cls, bytes_data, codings):
        encodings = codings
        for encoding in encodings:
            if not encoding:
                continue
            try:

                return encoding, bytes_data.decode(encoding)
            except Exception:
                pass
        return None, None

    @classmethod
    def decoding(cls, bytes_data):
        chinfo = chardet.detect(bytes_data)
        encodings = [chinfo['encoding'], 'utf8', 'gbk', 'ANSI']
        for encoding in encodings:
            if not encoding:
                continue
            try:

                return encoding, bytes_data.decode(encoding)
            except Exception:
                pass
        return None, None

    @classmethod
    def decoded(cls, bytes_data):
        chinfo = chardet.detect(bytes_data)
        encodings = [chinfo['encoding'], 'utf8', 'gbk', 'ANSI']
        for encoding in encodings:
            if not encoding:
                continue
            try:
                return bytes_data.decode(encoding)
            except Exception:
                pass
        return None


class FileUtils:
    """
    文件工具集
    """

    @classmethod
    def read(cls, filepath):
        with open(filepath, 'rb') as file:
            bytes_data = file.read()
            return StringUtils.decoding(bytes_data)


class ShutilUtils:
    """
    文件拷贝工具集
    """

    @staticmethod
    def compare_tree(src, dis):
        """比对dis目录是否具有src目录所有的文件（仅比对名称）"""
        is_copy = False
        files = scan_directory(src)
        for i, filepath in enumerate(files):
            filename = filepath[len(src):].lstrip('\\')
            filename = filename.lstrip('/')
            new_filepath = os.path.join(dis, filename)
            if not os.path.exists(new_filepath):
                is_copy = True
                break
        return is_copy

    @staticmethod
    def copy_tree(src, dis):
        """拷贝目录树"""
        files = scan_directory(src)
        if not os.path.exists(dis):
            os.makedirs(dis)

        for i, filepath in enumerate(files):
            filename = filepath[len(src):].lstrip('\\')
            filename = filename.lstrip('/')
            new_filepath = os.path.join(dis, filename)
            dir_path = os.path.dirname(new_filepath)

            if not os.path.isdir(dir_path):
                os.makedirs(dir_path, exist_ok=True)
            if os.path.exists(new_filepath):
                os.remove(new_filepath)
            shutil.copyfile(filepath, new_filepath)


def unique_filename(directory: str, name: str, suffix: str = ''):
    """
    生成一个独一无二的文件名
    :param directory: 文件所在目录
    :param name: 文件名
    :param suffix: 文件后缀  格式: .txt
    :return:
    """
    filename = os.path.abspath(os.path.join(directory, f'{name}{suffix}'))
    index = 1
    while os.path.exists(filename):
        filename = os.path.abspath(os.path.join(directory, f'{name}{index}{suffix}'))
        index += 1

    return filename
