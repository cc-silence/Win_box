import os
import requests
import random

from utils import Utils
from .app_utils import get_app


user_agent_data = """
Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/72.0.3626.121 Safari/537.36
Mozilla/5.0 (Windows NT 6.1; Trident/7.0; rv:11.0) like Gecko
Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/92.0.4482.0 Safari/537.36 Edg/92.0.874.0
Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/99.0.7113.93 Safari/537.36
Mozilla/5.0 (Windows NT 6.3; Win64; x64; rv:90.0) Gecko/20100101 Firefox/90.0
Mozilla/5.0 (Windows NT 10.0; WOW64; Trident/7.0; rv:11.0) like Gecko
Mozilla/5.0 (Windows NT 6.3; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.19 Safari/537.36 Edg/91.0.864.11
Mozilla/5.0 (Windows NT 6.3; Win64; x64; rv:88.0) Gecko/20100101 Firefox/88.0
Mozilla/5.0 (Windows NT 6.2; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/90.0.4430.85 Safari/537.36
Mozilla/5.0 (Windows NT 10.0; WOW64; Trident/7.0; rv:11.0) like Gecko Core/1.47.915.400 QQBrowser/9.4.8659.400
Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4460.0 Safari/537.36 Edg/91.0.849.0
Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:89.0) Gecko/20100101 Firefox/89.0
Mozilla/5.0 (Windows NT 6.3) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/90.0.4430.93 Safari/537.36
Mozilla/5.0 (Windows NT 10.0; WOW64; Trident/7.0; Touch; rv:11.0) like Gecko
Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/90.0.4430.30 Safari/537.36 Edg/90.0.818.14
Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/90.0.4422.0 Safari/537.36
Mozilla/5.0 (compatible; MSIE 10.0; AOL 9.7; AOLBuild 4346.13; Windows NT 6.2; WOW64; Trident/7.0; LCJB)
Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:90.0) Gecko/20100101 Firefox/90.0
Mozilla/5.0 (compatible; MSIE 10.0; Windows NT 10.0; WOW64; Trident/7.0; Sleipnir6/6.4.4; SleipnirSiteUpdates/6.4.4)
"""

user_agent_pool = [
    "Mozilla/5.0 (Windows NT 10.0; rv:86.0) Gecko/20100101 Firefox/86.0",
]
for i in user_agent_data.split("\n"):
    j = i.strip()
    if j:
        user_agent_pool.append(j)


class WebTool:
    apt_conf_path = "/etc/apt/apt.conf"

    headers = {
        "User-Agent": random.choice(user_agent_pool)
    }
    proxies = {"http": "", "https": ""}

    @classmethod
    def get_html(cls, url, use_proxy=True, **kwargs):
        """
        获取请求网页的网址
        :param url: 请求访问的网址
        :return 返回当前网页的源码
        """
        response = cls.connect(url, use_proxy=use_proxy, **kwargs)

        return response.text

    @classmethod
    def get_response(cls, url, use_proxy=True, **kwargs):
        """
        获取请求对象
        :param url: 请求访问的地址
        :param use_proxy: 是否使用代理 default True
        :param kwargs: 额外参数
        :return: response
        """
        return cls.connect(url, use_proxy=use_proxy, **kwargs)

    @classmethod
    def connect(cls, url, use_proxy=True, **kwargs):
        """
        链接网络，获取返回信息
        :param url:
        :return:
        """
        if use_proxy:
            gsc = get_app().config_manager.get_config('global')
            ip_b = gsc.get_prop('proxy.ip')
            ip_port = gsc.get_prop('proxy.port')
            _ip_port = f"http://{ip_b}:{ip_port}"
            cls.proxies["http"] = _ip_port
            cls.proxies["https"] = _ip_port
            kwargs['proxies'] = cls.proxies
        kwargs['headers'] = cls.headers
        return requests.get(url, **kwargs)

    @classmethod
    def aria2c_url(cls, path, url, num=1, use_proxy=True, keyword=None):
        """
        获取aria2c的下载地址
        :param path:
        :param url:
        :param num:
        :param use_proxy:
        :param kwargs: 额外下载参数
        :return:
        """
        cmd = ["aria2c", "-c", "-x", "16", "-k", "1M", "-l", "-"]

        if keyword:
            for key, value in keyword.items():
                cmd.append(f'{key}={value}')

        if use_proxy:
            gsc = get_app().config_manager.get_config('global')
            ip_b = gsc.get_prop('proxy.ip')
            ip_port = gsc.get_prop('proxy.port')
            proxy = f"--all-proxy=http://{ip_b}:{ip_port}"
            cmd.append(proxy)
        cmd.append("--file-allocation=none")
        cmd.append("--check-certificate=false")
        cmd.append(url)
        cmd.append("-d")
        cmd.append(path)
        return cmd

    @classmethod
    def create_apt_conf(cls):
        """
        创建apt的代理设置
        """
        gsc = get_app().config_manager.get_config('global')
        ip_b = gsc.get_prop('proxy.ip')
        ip_port = gsc.get_prop('proxy.port')

        _create_apt_config = False
        if os.path.exists(cls.apt_conf_path):
            with open(cls.apt_conf_path, "r") as fd:
                conf = fd.read()
                if conf.find(ip_b) == -1 or conf.find(str(ip_port)) == -1:
                    _create_apt_config = True
        else:
            _create_apt_config = True

        if _create_apt_config:
            proxy = f"http://{ip_b}:{ip_port}"
            conf = f"""Acquire::http::proxy \"{proxy}\";
    Acquire::https::proxy \"{proxy}\";
    """
            tmp_conf = "/tmp/apt.conf"
            cls._create_tmp_file(tmp_conf, cls.apt_conf_path, conf)

    @classmethod
    def remove_apt_conf(cls):
        if os.path.exists(cls.apt_conf_path):
            command = f"""sudo -S rm {cls.apt_conf_path}"""
            Utils.shell_run_cmd([command])

    @classmethod
    def _create_tmp_file(cls, tmp_path, dst_path, data):
        with open(tmp_path, "w") as fd:
            fd.write(data)
        # print("----------------创建路径--------------")
        command = f'sudo -S mv {tmp_path} {dst_path}'
        Utils.shell_run_cmd([command])
