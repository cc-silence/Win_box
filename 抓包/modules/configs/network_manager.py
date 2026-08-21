import enum

from PySide6.QtCore import QObject, Signal

from .configs import Config


class NetworkManagerConfig(Config):
    name = 'network_manager'

    _data = dict(
        pmkid=dict(
            mint=dict(
                interface='wlan0',  # 网卡设备
                scan_time=24,  # 扫描时间
                work_dir='/tmp/mtb-pmkid',
                save_dir='',
                interval=10,  # 界面刷新间隔时间
                auto_finish=180,  # 自动结束时间
                auto_open_dir=True,  # 自动打开目录
                page_index=0,  # 当前视图索引
                install_package_dir='',
            ),
            openwrt=dict(
                interface='wlan0',  # 网卡设备
                support_frequency_band=2,  # 支持频段数
                worker_band='2.4G',  # 工作频段
                scan_time=24,  # 扫描时间
                work_dir='/tmp/mtb-pmkid',  # 本地端，即将弃用！
                local_work_dir='/tmp/mtb/packet_capture',  # 本地端工作目录
                remote_work_dir='/tmp/mtb/packet_capture',  # 路由器端工作目录
                save_dir='',
                interval=10,  # 界面刷新间隔时间
                auto_finish=180,  # 自动结束时间
                pin_auto_finish=60,  # pin自动结束时间
                auto_open_dir=True,  # 自动打开目录
                page_index=0,  # 当前视图索引,即将弃用！
                install_package_dir='',
                memory_limit=5,  # 内存界限，路由器内存<=该值则停止抓包,单位为MB
                ssh=dict(  # 路由器SSH登录信息
                    host='192.168.11.1',
                    port=22,
                    user='root',
                    password=''
                ),
                crack_password=dict(
                    password_dir="./bin/crack_password.txt",
                    password_num=0
                ),

                depends=dict(  # 抓包依赖是否安装
                    pmkid=False,
                    tcpdump=False,
                    reaver=False,
                    nfs=False,
                ),
                functions=dict(  # 功能是否启用
                    pmkid=True,
                    tcpdump=True,
                    reaver=True,
                    nfs=True,
                ),
                supports=dict(
                    nfs=True,
                ),
                efficients=dict(
                    nfs=False,
                ),
            ),
        )
    )


def register(global_config):
    return NetworkManagerConfig


def unregister(global_config):
    return NetworkManagerConfig
