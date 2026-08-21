import os
import re
import time

from mlib import replace_keyword
from modules.ui_manager.network_manager.packet_capture.public.ap_utils import random_ap
from mlib.shell_exec import ShellExec
from mlib.ssh_utils import SSHClientWarp
from modules.ui_manager.network_manager.packet_capture.joblib import PCErrorCodes
from modules.ui_manager.network_manager.packet_capture.openwrt.public.context import OPCContext


class OpenwrtUtils:

    @classmethod
    def get_router_ip(cls, ssh_warp):
        ssh_client = ssh_warp.ssh_client
        host_keys = ssh_client.get_host_keys()
        router_ip: str = host_keys.keys()[0]
        router_ip = re.sub('.*\[|\].*', '', router_ip)
        return router_ip

    @classmethod
    def get_local_ip(cls, ssh_warp: SSHClientWarp):
        """
        获取本机从路由器分配的IP
        :param ssh_warp:
        :return:
        """
        router_ip = cls.get_router_ip(ssh_warp)
        index = router_ip.rfind('.')
        ip_segment = router_ip[:index]
        get_ip = r"ip addr | sed  's#.*\(%s.[[:digit:]]\{1,3\}\)/24.*#\1#p' -n" % ip_segment
        _, local_ip, _ = ShellExec.exec(get_ip)
        return local_ip

    @classmethod
    def scan_interface(cls, context: OPCContext):
        """
            扫描网卡并返回网卡列表
            :param context:
            :return:
            """
        interface = cls.get_wireless(context.ssh_warp, context.macaddr)
        if len(interface) != 0:
            return [interface]
        return []

    @classmethod
    def get_frequency_band(self, context: OPCContext):
        """
        获取当前路由器的频段数量，如，单频、双频、三频
        :param context:
        :return: 路由器频段数
        :rtype: str
        """
        return context.exec_cmd("echo $(uci show | grep wireless.radio[0,1,2]=wifi | wc -l)	", rm_lf=True)

    @classmethod
    def delete_wireless(cls, context: OPCContext):
        """
        删除系统默认生成的wifi热点，先检测默认热点是否存在，存在则开始删除热点。
        :param context:
        :return:
        """
        wireless_num = cls.get_frequency_band(context)  # 路由器当前频段数
        cmd = r"""
wireless_num=#wireless_num#
DeleteWireless(){
if [ "$(uci show | grep "wireless.default_radio*")" != "" ];then
    num=0	   #定义一个默认的数值0
    while [ ${num} -lt ${wireless_num} ];do
        uci del wireless.default_radio${num}; let num+=1 #删除默认热点
    done
    uci commit wireless #应用无线配置文件
fi
}
DeleteWireless >/dev/null 2>/dev/null
[ ! -z "$(uci show | grep "wireless.default_radio*")" ] && echo 1 || echo 0

""".replace('#wireless_num#', wireless_num)

        result = context.exec_cmd(cmd, rm_lf=True)
        if result == "0":
            return True
        return False

    @classmethod
    def change_wireless_nation_code(cls, context: OPCContext, driver):
        """
        修改Wifi设备的国家代码为台湾
        :param context:
        :param driver:
        :return:
        """
        context.exec_cmd(r"""
[  -z "$(uci show | grep  "wireless.#driver#.country=\'TW\'")" ] && uci set wireless.#driver#.country='TW'
"""
                         ).replace('#driver#', driver)

    @classmethod
    def get_radio_name(cls, context: OPCContext, frequency_band):
        """
        获取指定频段的设备名称（无线名称）
        :param context:
        :param frequency_band:
        :return:
        """
        driver = ''
        if frequency_band == '2':  # 2.4G频段
            driver = context.exec_cmd(r"""echo $(uci show | egrep "\'11g\'|\'2g\'" | awk -F. '{if(NR==1)print $2}')""",
                                      rm_lf=True)
        elif frequency_band in ['5', '6']:  # 5G频段 or 第三个频段，默认是5G频段
            driver = context.exec_cmd(r"""echo $(uci show | egrep "\'11a\'|\'5g\'" | awk -F. '{if(NR==1)print $2}')""",
                                      rm_lf=True)
            pass
        elif frequency_band == '4':  # 单频设备
            driver = "radio0"
        return driver if 'radio' in driver else ''

    @classmethod
    def get_wifi_iface(cls, context: OPCContext):
        if context.os_main_ver <= 18:
            class_name = context.exec_cmd("echo $(uci add wireless wifi-iface)", rm_lf=True)
        else:
            result = context.exec_cmd("uci show", rm_lf=True)
            number_str_set = set([str(i) for i in range(30)])
            exist_number_str_set = set(re.findall('wifinet(\d+)', result))
            number_str_set.difference_update(exist_number_str_set)
            class_name = 'wifinet{}'.format(min(number_str_set, key=lambda x: int(x)))
        return class_name

    @classmethod
    def add_monitor(cls, context: OPCContext):
        # 删除系统默认Wifi热点
        cls.delete_wireless(context)

        # 获取天线设备
        working_band = context.get_working_band()  # 工作频段
        driver = cls.get_radio_name(context, working_band)
        if not driver:
            return PCErrorCodes.OpenwrtNotFoundRadio

        # 修改设备的国家代码为TW台湾
        cls.change_wireless_nation_code(context, driver)

        host_name, wlan_mac = random_ap()  # 随即生成路由器名称和Mac地址

        # 获取一个没有使用的wifinet
        class_name = cls.get_wifi_iface(context)

        # 设置天线为监听模式
        cmd = replace_keyword(r"""
#创建监听热点================================================>
host_name="#host_name#"
wlan_mac="#wlan_mac#"
driver="#driver#"
class_name="#class_name#"

uci set wireless.${class_name}=wifi-iface
uci set wireless.${class_name}.device="${driver}"
uci set wireless.${class_name}.mode='monitor'
uci set wireless.${class_name}.ssid="${host_name}${test_name}"
uci set wireless.${class_name}.network='lan'
# uci set wireless.${class_name}.disable='1'
uci set wireless.${class_name}.macaddr="${wlan_mac}"
uci commit wireless
wifi reload > /dev/null	 #重新加载无线配置
""", keywords=[
            ('#driver#', driver),
            ('#class_name#', class_name),
            ('#host_name#', host_name),
            ('#wlan_mac#', wlan_mac)
        ])

        context.text(context.exec_cmd(cmd))

        result = context.exec_cmd('uci show', rm_lf=True)
        if host_name in result and wlan_mac in result:
            context.exec_cmd([f"uci set wireless.radio{i}.disabled='0'"
                              for i in range(4) if f"wireless.radio{i}" in result])
            cmd = ''.join([
                f"uci set wireless.{driver}.disabled='0'",
                "uci commit wireless; wifi reload > /dev/null",
            ])

            context.exec_cmd(cmd)
            context.success("监听热点创建完成")
            context.driver = driver
            context.macaddr = wlan_mac

            # 等待热点创建完成并设置mac地址（快照版本的openwrt-23.05通过uci设置mac地址不生效，需要手动设置）
            if len(cls.get_wireless(context.ssh_warp, context.macaddr)) == 0:
                context.text("监听热点创建失败")
                return PCErrorCodes.OpenwrtSetMonitorFailed

            test_bga_nac = ''
            # 检测网卡信道范围2.4G/5G
            if context.os_main_ver >= 21:  # bga nac 是802.11协议版本名，分别是2.4G 和 5.0G 的协议
                test_bga_nac = context.exec_cmd(rf"""uci show | grep "{driver}.band=" | cut -d "'" -f 2""", rm_lf=True)
            if not test_bga_nac:
                test_bga_nac = context.exec_cmd(rf"""uci show | grep "{driver}.hwmode=" | cut -d "'" -f 2""",
                                                rm_lf=True)

            if context.exec_cmd('iwinfo radio0 info | egrep "bgnac|nac"', rm_lf=True):
                channel = '1-165'
            elif context.exec_cmd(f"echo {test_bga_nac} | egrep '11a|5g'", rm_lf=True):
                channel = '36-165'
            else:
                channel = '1-13'
            context.channel = channel
            return {'driver': driver, 'host': host_name, 'bssid': wlan_mac}
        else:
            context.text("监听热点创建失败")
            return PCErrorCodes.OpenwrtSetMonitorFailed

    @classmethod
    def get_wireless(cls, ssh_warp: SSHClientWarp, macaddr):
        # 等待热点创建完成并设置mac地址（快照版本的openwrt-23.05通过uci设置mac地址不生效，需要手动设置）
        result = ''
        if len(macaddr) > 0:
            for i in range(10):
                result = ssh_warp.exec_cmd("""
    Monitor_driver=
    ori_mac=$(ip link | grep '803' | awk '{print $2}')
    if [ ! -z "$ori_mac" ];then
        test_mac=$(echo ${ori_mac} | sed "s/:/-/g" | tr '[a-z]' '[A-Z]')   #处理mac地址，把:替换成-，小写字母改成大写字母
        Monitor_driver=$(ifconfig | grep -i "${test_mac}" | awk '{print $1}')	   #提取mac地址
        ip link set dev $Monitor_driver down &>/dev/null
        ip link set dev $Monitor_driver address $macaddr &>/dev/null
        ip link set dev $Monitor_driver up &>/dev/null
    fi
    Monitor_driver=
    test_mac=$(echo $macaddr | sed "s/:/-/g" | tr '[a-z]' '[A-Z]')   #处理mac地址，把:替换成-，小写字母改成大写字母
    Monitor_driver=$(ifconfig | grep -i "${test_mac}" | awk '{print $1}')	   #提取mac地址
    echo ${Monitor_driver}
                            """.replace('$macaddr', macaddr), rm_lf=True).strip()
                if len(result) != 0:
                    break
                time.sleep(3)
        return result


    @classmethod
    def reload_wifi_config(cls, context: OPCContext):
        """
        重新加载无线配置
        :param context:
        :return:
        """
        context.exec_cmd("wifi reload > /dev/null")

    @classmethod
    def clear_monitor(cls, context: OPCContext):
        """

        :return:
        """
        if not context.ssh_warp.active:
            return
        cmd = r"""
#检测监听热点删除监听热点
CheckMonitor() {
while :;do
    monitor_name="$(uci show | grep 'monitor' | cut -d '.' -f 1,2)"  # 获取监听热点
    [ -z "${monitor_name}" ] && return 0	# 获取监控热点的变量为空则清理完成，退出循环
    for i in ${monitor_name};do	   #有监控热点循环删除监控热点	 
        uci delete $i	   #删除监控热点
    done
    uci commit wireless; wifi reload > /dev/null	# 监控热点删除后，应用无线配置和WiFi重新加载。
done
sleep 1
return 1
}
CheckMonitor
echo $?
"""
        result = context.exec_cmd(cmd, rm_lf=True)
        if result == "0":
            context.success("监听热点清理完成")

    @classmethod
    def clear_memory(cls, context: OPCContext, quiet=False):
        cmd = "echo 1 > /proc/sys/vm/drop_caches; echo 2 > /proc/sys/vm/drop_caches; echo 3 > /proc/sys/vm/drop_caches"
        context.exec_cmd(cmd)
        if not quiet:
            context.success("内存清理完成")

    @classmethod
    def get_memory_info(cls, context: OPCContext):
        text = context.ssh_warp.exec_read('echo $(free -m)')
        data = re.findall(r' (\d+)', text.strip())
        if len(data) < 6:
            raise RuntimeError(f"内存状态获取失败 free -m 输出：{text}")
        data_dict = {
            'total': int(data[0]),
            'used': int(data[1]),
            'free': int(data[2]),
            'shared': int(data[3]),
            'buff/cache': int(data[4]),
            'available': int(data[5]),
        }
        return data_dict

    @classmethod
    def get_disk_space(cls, context: OPCContext):
        text = context.ssh_warp.exec_read("df  | grep '.* /$'")
        data = re.findall(r' (\d+)', text.strip())
        if len(data) < 3:
            raise RuntimeError(f"硬盘状态获取失败 df m 输出：{text}")
        try:
            data_dict = {
                'total': int(data[0]),
                'used': int(data[1]),
                'available': int(data[2]),
            }
        except Exception as e:
            context.error("获取磁盘容量出错！：" + f'{text}\n' + str(data))
            raise
        return data_dict


def main():
    ssh = SSHClientWarp()
    ssh.connect('192.168.11.1', 22, 'root', '')
    text = ssh.exec_read('echo $(free -m)')
    data = text.strip().split(' ')[7:13]
    # total        used        free      shared  buff/cache   available
    data_dict = {
        'total': data[0],
        'used': data[1],
        'free': data[2],
        'shared': data[3],
        'buff/cache': data[4],
        'available': data[5],
    }
    print(data_dict['available'])


def get_memory_info():
    text = os.popen('echo $(free -m)').read()
    data = re.findall(r' (\d+)', text.strip())
    if len(data) < 6:
        raise RuntimeError(f"内存状态获取失败 free -m 输出：{text}")
    data_dict = {
        'total': int(data[0]),
        'used': int(data[1]),
        'free': int(data[2]),
        'shared': int(data[3]),
        'buff/cache': int(data[4]),
        'available': int(data[5]),
    }
    return data_dict


def get_disk_space():
    text = os.popen("df  | grep '.* /$'").read()
    data = re.findall(r' (\d+)', text.strip())
    if len(data) < 3:
        raise RuntimeError(f"硬盘状态获取失败 df m 输出：{text}")
    try:

        data_dict = {
            'total': int(data[0]),
            'used': int(data[1]),
            'available': int(data[2]),
        }
    except Exception as e:
        print("获取磁盘容量出错！：" + f'{text}\n' + str(data))
        raise
    return data_dict


if __name__ == '__main__':
    print(get_memory_info())
