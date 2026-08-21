from collections.abc import Iterable

from .app_utils import get_app

LINUX_ECHO_SL_CHARS = ('\\', 'a', 'b', 'c', 'e', 'f', 'n', 'r', 't', 'v', '0', 'x')
LINUX_ECHO_TR_CHARS = r"""!"#$&'()*/:;<>?^`| """


class XMLUtils:
    @staticmethod
    def get_text(nodelist):
        """Return the text data in an XML node
        http://docs.python.org/library/xml.dom.minidom.html"""
        rc = "".join(
            node.data for node in nodelist if node.nodeType == node.TEXT_NODE
        )
        return rc

    @staticmethod
    def get_element_text(element):
        return XMLUtils.get_text(element.childNodes)


def dump_ex(data, *, begin=''):
    """
    打印输出数据
    :param data: 任意需要打印的数据
    :param begin: 该参数不需要手动输入，缺省即可
    :return:
    """
    if isinstance(data, Iterable) and not isinstance(data, str):
        if isinstance(data, dict):
            for key, value in data.items():
                is_iter = isinstance(value, Iterable) and not isinstance(value, str)
                print(begin + str(key), end=': \n' if is_iter else ': ')
                dump_ex(value, begin=begin + '\t')
        else:
            for i, v in enumerate(data):
                is_iter = isinstance(v, Iterable) and not isinstance(v, str)
                print(begin + str(i), end=': \n' if is_iter else ': ')
                dump_ex(v, begin=begin + '\t')
    else:
        print(data)


def dump(data):
    """
    打印输出数据
    :param data: 任意需要打印的数据
    :param begin: 该参数不需要手动输入，缺省即可
    :return:
    """
    dump_ex(data)


def replace_keyword(src: str, keywords):
    """
    遍历keywords列表替换src中的关键字
    :param src: string
    :param keywords: [(key, value), ...]
    :return:
    """
    for data in keywords:
        src = src.replace(data[0], data[1])
    return src


def normal_string(string):
    """
    主要用于转义Linux操作系统echo输出的密码，转移后使用echo不需要使用"‘进行转义，使用如下
    example:
    passwd = "!@#$%^&*()-=_+`~"
    passwd_t = normal_string(passwd)
    os.system(f"echo -e {passwd_t} | sudo -S pwd")

    :param string: 密码字符串
    :return:  转义后的密码字符串
    """
    string = string.replace('\\', r'\\\\')
    string = "".join([f"\\{c}" if c in LINUX_ECHO_TR_CHARS else c for c in string])
    return string
