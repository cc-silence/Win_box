import csv
import getpass
import os
import re
import traceback

from mlib import get_app
from mlib.file_tool import StringUtils, unique_filename
from mlib.loginfo import Logger
from mlib.shell_exec import ShellExec
from modules.ui_manager.network_manager.packet_capture.public.hccapx_utils import open_hccapx
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage


def convert_pcap_to_hccapx(pcap_file):
    """
    将pcapng、pcap、cap文件转换为hccapx文件
    :param pcap_file:
    :return:
    """
    if not os.path.isfile("/usr/lib/libcrypto.so.1.1"):
        ShellExec.exec("cp ./bin/libcrypto.so.1.1 /usr/lib/",sudo=True)

    filename = os.path.basename(pcap_file)
    name, _ = os.path.splitext(filename)
    result = os.path.join(os.path.dirname(pcap_file), f'{name}.hccapx')
    ShellExec.exec(f'hcxpcapngtool --hccapx="{result}" "{pcap_file}"')
    ShellExec.chown(getpass.getuser(), result)
    return result


def analysis_pcap_handshake(wifi_table: dict, pcap_file: str) -> bool:
    """

    解析pcap文件，检测是否抓到握手包
    :param wifi_table:
    :param pcap_file:
    :return:
    """
    result = []
    # 读取pcap数据包
    if os.path.exists(pcap_file):
        # cmd = rf"echo -e 'q\n'| aircrack-ng '{pcap_file}' 2>/dev/null"
        hccapx_file = convert_pcap_to_hccapx(pcap_file)
        result = analysis_hccapx_handshake(wifi_table, hccapx_file)
    return result


def analysis_hccapx_handshake(wifi_table: dict, hccapx_file: str):
    """

    解析hccapx文件，检测是否抓到握手包
    :param wifi_table:
    :param hccapx_file:
    :return:
    """
    wifis = []
    # 读取hccapx数据包
    if os.path.exists(hccapx_file):
        hccapxs = open_hccapx(hccapx_file)
        for hccapx in hccapxs:
            wifi = wifi_table.get(hccapx.mac_ap)
            if not wifi:
                wifi = ap_template()
                wifi['bssid'] = hccapx.mac_ap
                wifi['essid'] = hccapx.essid
                wifi_table[wifi['bssid']] = wifi
            wifi['captured'] = True
            wifis.append(wifi)
        return wifis
    return wifis


def ap_template(use=False, captured=False, bssid='unknown', channel='unknown',
                speed='unknown', privacy='unknown', cipher='unknown',
                authentication='unknown', power='unknown', beacon='unknown',
                iv='unknown', essid='', wps=False, wps_locked=False, client=None):
    return dict(use=use,
                captured=captured,  # 是否已经捕获
                bssid=bssid,
                channel=channel,
                speed=speed,
                privacy=privacy,
                cipher=cipher,
                authentication=authentication,
                power=power,
                beacon=beacon,
                iv=iv,
                essid=essid,
                wps=wps,
                wps_locked=wps_locked,
                client=client if client else {}, )


def client_template(bssid='unknown', power='unknown', packets='unknown'):
    return dict(bssid=bssid,
                power=power,
                packets=packets)


def wifi_info_by_csv(csv_file, wifi_table=None):
    wifi_table = {} if wifi_table is None else wifi_table
    ######################
    # BSSID              #
    #   AP INFO LIST     #
    # Station MAC        #
    #   Client INFO LIST #
    ######################
    with open(csv_file, 'r') as file:
        try:
            line = None
            reader = csv.DictReader(file)
            for row in reader:
                if not isinstance(row, dict):
                    continue
                line = row.get(None)
                if line is None:
                    continue

                if not line:
                    continue
                elif line[0] == 'BSSID':
                    continue
                elif line[0] == 'Station MAC':
                    continue
                if len(line) in [15, 16]:
                    bssid = line[0].strip().upper()
                    channel = line[3].strip()
                    speed = line[4].strip()
                    privacy = line[5].strip()
                    cipher = line[6].strip()
                    authentication = line[7].strip()
                    power = line[8].strip()
                    beacon = line[9].strip()
                    iv = line[10].strip()
                    essid = line[13].strip() if line[13].strip() else '__hidden__'
                    o_eddid = essid
                    if essid.startswith('\\'):
                        hex_str = ''.join([i for i in essid.split('\\x') if i])
                        byte_data = bytes.fromhex(hex_str)
                        essid = StringUtils.decoded(byte_data)
                    if essid is None:
                        Logger.error("未能正确解析Wifi的essid：{}".format(o_eddid))
                        continue
                    if bssid in wifi_table:
                        wifi_info = wifi_table[bssid]
                        wifi_info.update(dict(
                            use=False,
                            captured=False,  # 是否已经捕获
                            bssid=bssid,
                            channel=channel,
                            speed=speed,
                            privacy=privacy,
                            cipher=cipher,
                            authentication=authentication,
                            power=power,
                            beacon=beacon,
                            iv=iv,
                            essid=essid,
                            client={})
                        )
                    else:
                        wifi_table[bssid] = ap_template(use=False,
                                                        captured=False,  # 是否已经捕获
                                                        bssid=bssid,
                                                        channel=channel,
                                                        speed=speed,
                                                        privacy=privacy,
                                                        cipher=cipher,
                                                        authentication=authentication,
                                                        power=power,
                                                        beacon=beacon,
                                                        iv=iv,
                                                        essid=essid,
                                                        client={})
                elif len(line) in [7, 8]:  # 7
                    client = line[0].strip()  # Station MAC
                    power = line[3].strip()  # Power
                    packets = line[4].strip()  # # packets
                    bssid = line[5].strip()  # BSSID
                    if bssid in wifi_table:
                        if 'client' not in wifi_table[bssid]:
                            wifi_table[bssid]['client'] = {}
                        client_table = wifi_table[bssid]['client']
                        client_table[client] = dict(
                            bssid=client,
                            power=power,
                            packets=packets
                        )
                else:
                    print('wifi_info error line', line)
                    pass
        except Exception:
            traceback.print_exc()
    return wifi_table


def wps_info_by_pcap(pcap_file, wifi_table):
    """
    通过tshark获取wifI的wps状态
    :param pcap_file:
    :param wifi_table:
    :return:
    """
    wifi_table = {} if wifi_table is None else wifi_table
    args = ['tshark',
            '-n',
            '-Y', '"wps.wifi_protected_setup_state && wlan.da == ff:ff:ff:ff:ff:ff"',
            '-T', 'fields',
            '-e', 'wlan.ta',
            # '-e', 'wlan.ssid',
            '-e', 'wlan.tcprep.trsmt_pow',
            '-e', 'wlan.ds.current_channel',
            '-e', 'wps.ap_setup_locked',
            '-E', 'separator=,',
            '-r', f'"{pcap_file}"'
            ]
    _, out, _ = ShellExec.sudo_exec(' '.join(args))
    out: str
    for line in out.splitlines():
        if not re.search(r'([0-9a-f]{2}:){5}[0-9a-f]{2}', line, re.I):
            continue
        #
        if ',' in line:
            # 提取bssid, power, channel, locked
            bssid, power, channel, locked = line.split(',')
            bssid = bssid.strip().upper()
            power: str = power.strip()
            channel = channel.strip()
            locked = locked.strip()
            if power.isdigit():
                power = str(-100 + int(power))
            else:
                power = 'unknown'

            if bssid in wifi_table:
                wifi_info = wifi_table[bssid]
                wifi_info['wps'] = True
                wifi_info['wps_locked'] = bool('l' in locked)
            else:
                wifi_table[bssid] = ap_template(bssid=bssid, power=power, channel=channel, wps=True,
                                                wps_locked=bool('l' in locked))
    return wifi_table


def wps_info_by_wps(wps_file, wifi_table):
    # | egrep '1\.0|2\.0' |egrep '([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}' -o | sort -u | uniq
    # > wps.txt
    with open(wps_file) as file:
        for bssid in file.readlines():
            bssid = bssid.strip()
            if not bssid:
                continue

            if not re.search(r'([0-9a-f]{2}:){5}[0-9a-f]{2}', bssid, re.I):
                continue
            if bssid in wifi_table:
                wifi_info = wifi_table[bssid]
                wifi_info['wps'] = True
                wifi_info['wps_locked'] = False
            else:
                wifi_table[bssid] = ap_template(bssid=bssid, wps=True, wps_locked=False)
    return wifi_table


def verify_pcap(context, pcap_file):
    """
    验证是否抓到有效的握手包
    :param pcap_file:
    :return:
    """
    return _verify_handshake(context, pcap_file, analysis_pcap_handshake)


def verify_hccapx(context, hccapx_file):
    """
    验证是否抓到有效的握手包
    :param hccapx_file:
    :return:
    """
    return _verify_handshake(context, hccapx_file, analysis_hccapx_handshake)


def _verify_handshake(context, filepath, analysis_function):
    """
   验证是否抓到有效的握手包,并将结果更新至wifi_table
   :param context:
   :param filepath:
   :param analysis_function:
   :return: 返回已经抓到的有效握手包信号字典{'bssid': 'mac: ...'}
   """
    # 读取pcap数据包
    new_wifi_table = analysis_function(context.wifi_table, filepath)
    if new_wifi_table:
        # 如果存在有效的握手包则在更新界面wifi表后更新界面显示
        msg = dict(
            type=PCMessage.UpdateTreeItems,
            data=context.wifi_table
        )
        context.send_message(msg, context.message.UpdateInterface)
    # 将所有捕获到包的wifi信息提取出来
    pcap_table = {}
    # for wifi in new_wifi_table.values():
    for wifi in new_wifi_table:
        if wifi['captured']:
            wifi_brief = f"mac: {wifi['bssid']}, 强度: {wifi['power']}, 名称: {wifi['essid']}\n"
            pcap_table[wifi['bssid']] = wifi_brief

            # 写入数据
            with open(context.save_dir+"/包详细列表", "a+") as fr:
                fr.write(wifi_brief+"\n")
    return pcap_table


def get_wifi_table_summary(context):
    pcap_table = {}
    for wifi in context.wifi_table.values():
        if wifi['captured']:
            wifi_brief = f"mac: {wifi['bssid']}, 强度: {wifi['power']}, 名称: {wifi['essid']}\n"
            pcap_table[wifi['bssid']] = wifi_brief
    return pcap_table


def normname(filename):
    return filename.replace(":", "-")


def write_hccapx(save_dir, bssid, data_list):
    filepath = unique_filename(save_dir, f'{normname(bssid)}.hccapx')
    with open(filepath, 'wb') as f:
        for data in data_list:
            f.write(data)