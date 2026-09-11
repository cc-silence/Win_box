#!/bin/sh
# ============================================================
# hcxdumptool 自动空闲射频版(0打扰模式) —— Netgear R6220 双频
# OpenWrt (mips, MT7621, hcxdumptool 6.2.4)
#
# 工作方式(零影响设计, 移植自 xtr8488 v3):
#   1. 自动检测 radio0(2.4G)/radio1(5G) 哪些空闲(无已启用接口 且 无运行中的网卡)
#   2. 用 iw 在每个空闲 phy 上直接创建原始监听接口(hcxmon*), 随机MAC,
#      不写 /etc/config/wireless、不执行 wifi reload —— 现有WiFi零打扰;
#      有几个空闲就开几路, 并行抓包
#   3. 退出/Ctrl-C 只删除本次创建的 hcxmon* 接口, 系统不留痕迹
#
# 多路实时视图(移植自 xtr8488 v3):
#   hcxdumptool 的刷屏输出(扫描状态/AP/客户端)按路写入各自日志
#   cap/run_<接口>_<序号>.log; 终端以 REFRESH_SECS 秒/帧 清屏重绘,
#   每路显示: 当前信道 + 已抓字节 + 最近捕获的AP/客户端行
#
# r6220 适配要点(与 xtr8488 的差异):
#   - hcxdumptool 6.2.4 用 -o 输出(不是 -w)
#   - 5G(wlan1, mt76x2e) 必须用 -c 指定 DFS-free 信道, 否则报 driver error;
#     DFS 信道(52-144)在监听下会触发 radar detection, 只能跳 DFS-free 信道
#   - 2.4G(wlan0, mt7603e) 全频段跳频: -c 1..13
#   - 5G 全频段跳频(仅 DFS-free): -c 36,40,44,48,149,153,157,161,165
#   - busybox ash: 不用 [[ ]], $((0008)) 前先脱前导零(致命八进制错误)
#   - 弱机(120MB RAM, 无swap): 实时视图刷新率降到 3 秒/帧
# ============================================================
red='\e[91m'
green='\e[92m'
yellow='\e[1;33m'
magenta='\e[95m'
cyan='\e[96m'
none='\e[0m'

CREATED_IFS=""              # 本次创建的监听接口名单(hcxmon*)
CAP_DIR="/root/cap"
LOCK="/tmp/.hcx_r6220.lock"
PIDS=""                     # 本次启动的抓包进程PID
GRACE_POLL_SECS=3           # TERM 后每多少秒轮询查活一次
GRACE_MAX_POLLS=5           # 最多轮询查活几次 (3s x 5 = 15s 耐心); 全部退出即提前结束
REFRESH_SECS=3              # 实时多路视图刷新间隔(秒/帧), 弱机用3秒
RUNLOGS=""                  # 本次启动的各路日志文件路径(run_<接口>_####.log)

# 5G DFS-free 信道列表(避免 radar detection 导致 driver error), 逗号分隔自动跳频
CH_5G="36,40,44,48,149,153,157,161,165"
# 2.4G 全频段信道列表, 逗号分隔自动跳频
CH_2G="1,2,3,4,5,6,7,8,9,10,11,12,13"

#依赖检查
for c in hcxdumptool iw ip hexdump
do
    if ! command -v ${c} >/dev/null 2>&1
    then
        echo -e "${red}缺少工具: ${c}, 请先安装后再运行本脚本${none}" && exit
    fi
done

# 确保抓包输出目录存在(不同设备可能未预建)
mkdir -p "${CAP_DIR}"

#MAC地址文本的函数
mac_addr() {
    mkdir -p /etc/config/scp
cat > /etc/config/scp/mac.txt << "EOF"
vivo-S1@48:87:64
Galaxy-S10@60:f1:89
HUAWEI_Mate_9@30:74:96
Galaxy-S20@60:f1:89
vivo-X50-Pro@06:27:C0
HUAWEI_nova_3i@f8:c3:9e
vivo-Y7s@2C:FF:EE
Android-TV@f8:4f:ad
OPPO-Reno@C4:E3:9F
vivo-X50@82:41:C2
Homor_8@A4:CA:A0
iPhone@54:33:cb
OPPO-R11@4C:18:9A
nova_5_Pro@d4:62:ea
OPPO-Reno4-5G@B0:B5:C3
HUAWEI_nova@88:44:77
OPPO-Reno@44:AE:AB
iPhone-7@7C:50:49
HUAWEI-Mate-8@94:FE:22
iPhone@E4:B2:FB
Redmi-Note-5A@04:B1:67
honor-8X-Max@34:12:F9
HUAWEI-P10-Plus@70:8A:09
HUAWEI-9plus@0C:B5:27
HUAWEI-9plus@F8:C3:9E
xiaodu-home1C@88:DA:33
HUAWEI-P30@24:DA:33
HUAWEI-10Plus@D4:62:EA
HUAWEI-Mate-9@F0:C8:50
Honer-8C@68:A0:3E
HUAWEI-nova7-5G@42:EC:71
HUAWEI-Mate-20@B4:86:55
vivo-x21@28:31:66
HUAWEI-Mate-30@C2:79:49
HUAWEI-P30@14:3C:C3
HUAWEI-P20-Pro@F0:0F:EC
OPPO-A93-5G@9C:93:8F
OPPO-A93-5G@0C:93:8F
vivo-X30@20:31:1C
vivo-Y83@3C:A5:81
vivo-Y75A@70:47:E9
vivo_Y7s@F8:E7:A0
vivo_Y9s@3C:86:D1
HONOR-9X@54:92:09
vivo-Y5s@64:2C:0F
HUAWEI_P10@20:54:FA
OPPO_R11@94:D0:29
HUAWEI_P30_Pro@D4:62:EA
HUAWEI_nova_7_Pro_5G@F2:DD:0D
vivo_X30@BE:7B:92
iPhone-x@D8:8F:76
HUAWEI_nova_7_SE_5G@D6:27:26
iPhone-x@72:59:C9
OPPO_Reno3_Pro_5G@B4:A5:AC
HUAWEI_nova_5_Pro@AC:E3:42
iPhone-x@F6:75:25
nova_5_Pro@30:A2:C2
vivo-S1@9A:D9:8C
vivo-Y85@88:F7:BF
HUAWEI-nova-6-SE@BA:AE:D7
HUAWEI-nova-7-SE-5G@1A:25:79
HUAWEI-nova-7-SE-5G@62:BB:2A
HUAWEI-nova-2s@6C:B7:49
vivo-Y83@3C:A5:81
vivo-Y5s@64:2C:0F
HUAWEI-nova-5-Pro@44:D7:91
HUAWEI-P40@32:2A:7D
vivo-Z6@8E:13:A4
vivo-Y83A@20:F7:7C
EOF
}

mac_name() {
    test ! -e /etc/config/scp/mac.txt && echo -e "${red}没有找到mac地址列表${none}" && exit
    get_random_num=$(cat /etc/config/scp/mac.txt | wc -l)
    if [ "${get_random_num}" == "0" ]
    then
        echo "list is null , please check list !" && exit
    fi
    num=1
    while true
    do
        # 均匀随机取 1..N 行 (awk srand 兼容 R6220 无 $RANDOM 的 busybox ash)
        mac_line=$(awk -v n="${get_random_num}" 'BEGIN{srand();print int(rand()*1000000%n)+1}')
        host_name=$(sed -n "${mac_line}p" /etc/config/scp/mac.txt | cut -d '@' -f 1 | sed -n "1p")
        wlan_mac="$(sed -n "${mac_line}p" /etc/config/scp/mac.txt | cut -d '@' -f 2)$(hexdump -n 3 -e '/1 ":%02x"' /dev/urandom)"
        # 格式兜底: 行格式异常(取不到热点名/前缀, 或前缀不是 8 位)时先提示再重试取行
        if [ -n "${host_name}" ] && [ -n "${wlan_mac}" ] && [ "$(echo "${wlan_mac}" | wc -L)" = "17" ]
        then
            break
        fi
        echo -e "${yellow}mac地址列表第 ${mac_line} 行格式异常(应为: 热点名@xx:xx:xx 8位前缀), 重试取行...${none}"
        if [ "${num}" = "100" ]
        then
            echo -e "${red}重试100次仍失败, 请检查 /etc/config/scp/mac.txt 格式${none}" && exit
        fi
        let num=num+1
    done
}

#检测哪些 radio 空闲(无已启用接口 且 无运行中的网卡)
detect_idle_radios() {
    IDLE_RADIOS=
    BUSY_RADIOS=
    RADIO_COUNT=$(uci show wireless 2>/dev/null | grep -c '=wifi-device')
    if [ "${RADIO_COUNT}" = "0" ]
    then
        echo -e "${red}/etc/config/wireless 中没有找到任何射频(wifi-device), 请先确认无线已配置${none}"
        exit 1
    fi
    for r in $(uci show wireless | grep '=wifi-device' | sed 's/wireless\.//; s/=.*//')
    do
        idx=${r#radio}
        busy=0
        for sec in $(uci show wireless | grep '=wifi-iface' | sed 's/wireless\.//; s/=.*//')
        do
            [ "$(uci get wireless.${sec}.device 2>/dev/null)" = "${r}" ] || continue
            [ "$(uci get wireless.${sec}.disabled 2>/dev/null)" = "1" ] && continue
            busy=1
            break
        done
        if [ "${busy}" = "0" ]
        then
            for d in $(ls /sys/class/net 2>/dev/null)
            do
                case "${d}" in
                    phy${idx}-*) busy=1; break ;;
                    hcxmon*)     busy=1; break ;;
                esac
            done
        fi
        if [ "${busy}" = "1" ]
        then
            BUSY_RADIOS="${BUSY_RADIOS} ${r}"
        else
            IDLE_RADIOS="${IDLE_RADIOS} ${r}"
        fi
    done
}

#TERM 后宽限轮询: 每 GRACE_POLL_SECS 秒检查一次, 传入的进程全部退出则提前返回
all_dead() {
    for p in "$@"
    do
        kill -0 "${p}" 2>/dev/null && return 1   # 任何一个还活着 -> 未全部退出
    done
    return 0
}
finish_with_grace() {
    if [ "$#" -eq "0" ]
    then
        return 0
    fi
    if all_dead "$@"
    then
        return 0
    fi
    round=0
    while [ "${round}" -lt "${GRACE_MAX_POLLS}" ]
    do
        sleep "${GRACE_POLL_SECS}"
        if all_dead "$@"
        then
            return 0
        fi
        let round=round+1
    done
    for p in "$@"
    do
        kill -9 "${p}" >/dev/null 2>&1
    done
}

#智能残留处理: 外部抓包进程(无 hcxmon 接口)拒绝启动; 本脚本崩溃遗留则回收
sweep_stale_ifaces() {
    HCX_CNT=$(ps w 2>/dev/null | grep 'hcxdumptool -i' | grep -cv grep)
    MON_CNT=$(ls /sys/class/net 2>/dev/null | grep -c '^hcxmon')
    if [ "${HCX_CNT}" -gt 0 ] && [ "${MON_CNT}" -eq 0 ]
    then
        echo -e "${red}检测到外部 hcxdumptool 进程正在运行(非本脚本创建), 为避免冲突请先停止它${none}"
        exit 1
    fi
    if [ "${HCX_CNT}" -gt 0 ]
    then
        echo -e "${yellow}发现上次未正常退出遗留的抓包进程, 正在回收...${none}"
        STALE_PIDS=$(ps w 2>/dev/null | grep 'hcxdumptool' | grep 'hcxmon' | grep -v grep | awk '{print $1}')
        for pid in ${STALE_PIDS}
        do
            kill -TERM "${pid}" >/dev/null 2>&1
        done
        finish_with_grace ${STALE_PIDS}
    fi
    for d in $(ls /sys/class/net 2>/dev/null)
    do
        case "${d}" in
            hcxmon*)
                iw dev "${d}" del >/dev/null 2>&1 \
                    && echo -e "${yellow}已清理残留的监听接口: ${d}${none}"
                ;;
        esac
    done
    # 清理上次遗留的日志文件
    for stale_log in ${CAP_DIR}/run_hcxmon_*.log ${CAP_DIR}/run_hcxmon[0-9]*.log
    do
        [ -e "${stale_log}" ] && rm -f "${stale_log}" 2>/dev/null
    done 2>/dev/null
}

#在空闲 radio 上用 iw 直接创建原始监听接口(不写任何配置文件)
create_raw_monitor() {
    r="$1"
    idx=${r#radio}
    band=$(uci get wireless.${r}.band 2>/dev/null)
    [ -z "${band}" ] && band=$(uci get wireless.${r}.hwmode 2>/dev/null)
    mac_name
    name="hcxmon${idx}"
    if iw phy${idx} interface add ${name} type monitor addr ${wlan_mac} >/dev/null 2>&1 \
        && ip link set ${name} up >/dev/null 2>&1
    then
        CREATED_IFS="${CREATED_IFS} ${name}"
        # 记录该接口的频段, 供启动 hcxdumptool 时选择信道列表
        # (busybox ash 不支持动态变量名直接赋值, 必须用 eval)
        case "${band}" in
            2g|11g|bg|b) eval "BAND_${name}=2g" ;;
            5g|11a|a)    eval "BAND_${name}=5g" ;;
            *)           eval "BAND_${name}=" ;;
        esac
        echo -e "${cyan}已创建: ${r}(band:${band}) -> 接口[${name}] 随机MAC[${wlan_mac}] 热点名[${host_name}]${none}"
    else
        iw dev ${name} del >/dev/null 2>&1
        echo -e "${red}${r}(phy${idx}) 创建监听接口失败, 已跳过该射频${none}"
    fi
    sleep 1
}

# ---------------- 命名: hcxmon_radio<idx>_<4位补零序号>.pcapng ----------------
# 按接口/射频维护独立序号, 不依赖系统时间。每个射频从 cap 目录里已有"该射频前缀"
# 的最大序号继续 +1(4位补零 0001/0002/...), 重启多少次都不撞名、不覆盖旧包。
# [FIX] 先脱前导零再算术: busybox ash 的 $(( )) 把 "0008" 当非法八进制, 致命。
next_cap_file() {
    iface="$1"
    idx=${iface#hcxmon}
    prefix="hcxmon_radio${idx}"
    max=0
    for f in ${CAP_DIR}/${prefix}_*.pcapng
    do
        [ -e "${f}" ] || continue
        num=$(basename "${f}" | sed -n "s/^${prefix}_\([0-9][0-9]*\)\.pcapng$/\1/p")
        [ -n "${num}" ] || continue
        nums=$(printf '%s' "${num}" | sed 's/^0*//')
        [ -n "${nums}" ] || nums=0
        if [ "${nums}" -gt "${max}" ]
        then
            max="${nums}"
        fi
    done
    max=$((max+1))
    seq4=$(printf '%04d' "${max}" 2>/dev/null)
    [ -n "${seq4}" ] || seq4="${max}"
    printf '%s/%s_%s.pcapng' "${CAP_DIR}" "${prefix}" "${seq4}"
}

#启动自检: 与 PIDS 一一对应验活, 异常退出的进程对应接口一并摘除
verify_captures() {
    ALIVE_IFS=
    set -- ${CREATED_IFS}
    for p in ${PIDS}
    do
        drv="${1}"
        shift
        if [ -n "${drv}" ] && kill -0 "${p}" 2>/dev/null
        then
            ALIVE_IFS="${ALIVE_IFS} ${drv}"
        elif [ -n "${drv}" ]
        then
            echo -e "${red}${drv} 的抓包进程未能运行, 已移除该接口${none}"
            iw dev ${drv} del >/dev/null 2>&1
        fi
    done
    CREATED_IFS="${ALIVE_IFS}"
}

#清理: 先TERM让hcxdumptool优雅收尾(补全pcapng文件尾), 再宽限轮询等它退出;
#      只杀本脚本启动的进程, 只删本次创建的接口
cleanup_capture() {
    for p in ${PIDS}
    do
        kill "${p}" >/dev/null 2>&1
    done
    finish_with_grace ${PIDS}
    if [ -n "${CREATED_IFS}" ]
    then
        for i in ${CREATED_IFS}
        do
            iw dev ${i} del >/dev/null 2>&1
        done
        CREATED_IFS=
        echo ""
        echo -e "${yellow}已删除本次创建的监听接口, 未触碰你的任何WiFi配置${none}"
    fi
    rm -f "${LOCK}" >/dev/null 2>&1
    if [ -n "${OUT_FILES}" ]
    then
        echo ""
        echo -e "${green}本次抓包文件:${none}"
        for f in ${OUT_FILES}
        do
            echo -e "  ${f} ($(wc -c < "${f}" 2>/dev/null || echo 0) B)"
        done
        echo -e "${green}收尾明细见日志:${none}"
        for rl in ${RUNLOGS}
        do
            echo -e "  ${rl}"
        done
    fi
}

# ========================== 主流程(0打扰模式) ==========================
# 不修改无线配置、不 reload wifi —— 只用 iw 在空闲射频上创建 hcxmon* 监听接口
# 有几个空闲射频就开几路, 退出/Ctrl-C 只删 hcxmon*

#运行锁: 同时只允许一个实例
if [ -f "${LOCK}" ]
then
    OLD_PID=$(cat "${LOCK}" 2>/dev/null)
    if [ -n "${OLD_PID}" ] && kill -0 "${OLD_PID}" 2>/dev/null
    then
        # 匹配脚本族名(hcxdumptool_*), 避免误杀碰巧同 PID 的无关进程
        if grep -aq "hcxdumptool_" /proc/${OLD_PID}/cmdline 2>/dev/null
        then
            echo -e "${yellow}已有抓包实例(PID=${OLD_PID})正在运行, 发送TERM停止旧实例...${none}"
            kill -TERM "${OLD_PID}" 2>/dev/null
            WAIT=0
            while [ "${WAIT}" -lt 20 ]
            do
                kill -0 "${OLD_PID}" 2>/dev/null || break
                sleep 1
                let WAIT=WAIT+1
            done
            if kill -0 "${OLD_PID}" 2>/dev/null
            then
                echo -e "${red}旧实例未能响应TERM, 强制KILL-9...${none}"
                kill -9 "${OLD_PID}" 2>/dev/null
                sleep 1
            fi
        else
            echo -e "${yellow}锁内 PID(${OLD_PID}) 不是本脚本进程, 视为失效锁直接清理(不触碰该进程)${none}"
        fi
    else
        echo -e "${yellow}清理失效的运行锁...${none}"
    fi
    rm -f "${LOCK}"
fi
echo $$ > "${LOCK}"

#HUP/INT/TERM 收尾 & EXIT 清理(统一出口, 幂等)
#  - 信号(INT/TERM/HUP) -> do_cleanup_exit: 清理 + exit 130
#  - 正常退出 -> EXIT trap -> cleanup_on_exit: 清理 + 透传退出码
#  - CLEANING 重入保护: 清理期间再按信号立即退出, 不重复清理
CLEANING=0
do_cleanup_exit() {
    if [ "${CLEANING}" = "0" ]
    then
        CLEANING=1
        cleanup_capture
    fi
    exit 130
}
cleanup_on_exit() {
    st=$?
    if [ "${CLEANING}" = "0" ]
    then
        CLEANING=1
        cleanup_capture
    fi
    exit ${st}
}
trap "do_cleanup_exit" INT TERM HUP
trap "cleanup_on_exit" EXIT

#清理残留监听接口和外部进程
sweep_stale_ifaces

#检测空闲射频
detect_idle_radios

if [ -n "${BUSY_RADIOS}" ]
then
    echo -e "${cyan}正在使用的射频(跳过):${none}"
    for r in ${BUSY_RADIOS}
    do
        echo -e "  ${r}"
    done
fi
if [ -n "${IDLE_RADIOS}" ]
then
    echo -e "${green}空闲射频(将用于抓包):${none}"
    for r in ${IDLE_RADIOS}
    do
        echo -e "  ${r}"
    done
else
    echo -e "${yellow}没有检测到空闲射频, 当前无线均在使用中${none}"
    rm -f "${LOCK}"
    exit 0
fi

#在每个空闲射频上创建原始监听接口
for r in ${IDLE_RADIOS}
do
    create_raw_monitor "${r}"
done

if [ -z "${CREATED_IFS}" ]
then
    echo -e "${red}没有成功创建任何监听接口, 退出${none}"
    rm -f "${LOCK}"
    exit 1
fi

#hcxdumptool 输出重定向到日志文件, 终端只留简洁提示
PIDS=
OUT_FILES=
RUNLOGS=
for drv in ${CREATED_IFS}
do
    OUT=$(next_cap_file "${drv}")
    # 防御: 输出路径为空则摘除该路接口并跳过
    if [ -z "${OUT}" ]
    then
        echo -e "${red}${drv} 生成输出路径失败(空), 已删除该接口并跳过这一路${none}"
        iw dev ${drv} del >/dev/null 2>&1
        NEW_IFS=
        for d in ${CREATED_IFS}
        do
            [ "${d}" = "${drv}" ] || NEW_IFS="${NEW_IFS} ${d}"
        done
        CREATED_IFS=${NEW_IFS# }
        continue
    fi
    seqpart=$(basename "${OUT}" | sed -n 's/^.*_\([0-9][0-9]*\)\.pcapng$/\1/p')
    LF="${CAP_DIR}/run_${drv}_${seqpart}.log"
    OUT_FILES="${OUT_FILES} ${OUT}"
    RUNLOGS="${RUNLOGS} ${LF}"
    eval "OUTPK_${drv}=\"${OUT}\""
    eval "LFPK_${drv}=\"${LF}\""
    # 按接口实际频段选择信道列表(不再写死 hcxmon0=2.4G/hcxmon1=5G,
    # 兼容 radio0=5G/radio1=2.4G 的设备如 11.1)
    eval "bd=\$BAND_${drv}"
    case "${bd}" in
        2g)
            hcxdumptool -i "${drv}" -c ${CH_2G} -o "${OUT}" --active_beacon --enable_status=15 >> "${LF}" 2>&1 &
            ;;
        5g)
            hcxdumptool -i "${drv}" -c ${CH_5G} -o "${OUT}" --active_beacon --enable_status=15 >> "${LF}" 2>&1 &
            ;;
        *)
            hcxdumptool -i "${drv}" -o "${OUT}" --active_beacon --enable_status=15 >> "${LF}" 2>&1 &
            ;;
    esac
    PIDS="${PIDS} $!"
    echo -e "${green}抓包已启动: ${drv} -> ${OUT} (PID=$!)${none}"
done

#等待几秒再自检
sleep 3
verify_captures

if [ -z "${CREATED_IFS}" ]
then
    echo -e "${red}所有抓包进程均未能运行, 全部清理后退出${none}"
    cleanup_capture
    exit 1
fi

echo ""
echo -e "${magenta}正在并行抓包(${CREATED_IFS})... 每 ${REFRESH_SECS} 秒一帧实时视图, 按 Ctrl-C 停止并自动清理${none}"
echo -e "${magenta}hcxdumptool 明细输出已存入: ${CAP_DIR}/run_<接口>_####.log${none}"
echo ""

#实时多路视图: 每 REFRESH_SECS 秒清屏重绘
#每路显示: 当前信道(SCAN-FREQUENCY行) + 已抓字节 + 最近 AP/客户端捕获行
SECS=0
# 每路显示行数按路数自适应(约25行终端一屏放下): 2路9行/3路5行/4路3行
set -- ${CREATED_IFS}
NR=$#
ROWS=$(( (25 - 3 - 2 * NR) / NR ))
[ "${ROWS}" -lt "3" ] && ROWS=3
[ "${ROWS}" -gt "10" ] && ROWS=10
while true
do
    if all_dead ${PIDS}
    then
        break
    fi
    sleep "${REFRESH_SECS}"
    SECS=$((SECS + REFRESH_SECS))
    printf '\033[H\033[2J'
    echo "================================================================"
    echo "  [已抓包 ${SECS}s] ${NR} 路实时视图 | Ctrl-C 停止并收尾 | 明细: run_<接口>_####.log"
    echo "================================================================"
    for drv in ${CREATED_IFS}
    do
        eval "lf=\"\$LFPK_${drv}\""
        eval "f=\"\$OUTPK_${drv}\""
        ch=$(grep -a SCAN-FREQUENCY "${lf}" 2>/dev/null | tail -n 1 | sed -n 's/^.*SCAN-FREQUENCY/SCAN-FREQUENCY/p')
        sz=$(wc -c < "${f}" 2>/dev/null || echo 0)
        rd=${drv#hcxmon}
        bd=$(uci get wireless.radio${rd}.band 2>/dev/null)
        [ -z "${bd}" ] && bd=$(uci get wireless.radio${rd}.hwmode 2>/dev/null)
        # 归一化为友好频段名: 2g/11g/bg/b -> 2.4G, 5g/11a/a -> 5G
        case "${bd}" in
            2g|11g|bg|b) bd="2.4G" ;;
            5g|11a|a)    bd="5G" ;;
        esac
        title="--- ${drv}"
        [ -z "${bd}" ] || title="${title} (radio${rd}/${bd})"
        echo ""
        echo "${title}   ${ch}   已抓 ${sz} B ---"
        rows=$(grep -a '[0-9a-f]\{12\}' "${lf}" 2>/dev/null | tail -n ${ROWS})
        if [ -z "${rows}" ]
        then
            echo "（暂无捕获）"
        else
            echo "${rows}"
        fi
    done
done

CLEANING=1    # 正常收尾已在此显式执行, EXIT 陷阱不再二次清理(避免再等一轮轮询)
cleanup_capture
echo -e "${yellow}正在退出程序...${none}"
exit 0
