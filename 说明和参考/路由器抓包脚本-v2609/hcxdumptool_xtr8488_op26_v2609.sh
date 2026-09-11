#!/bin/sh
# ============================================================
# hcxdumptool 自动空闲射频版(raw模式)v3 —— TP-Link TL-XTR8488 三频
# OpenWrt SNAPSHOT r36271-6a3efb9c26 (mediatek/filogic, apk)
#
# 工作方式(零影响设计):
#   1. 自动检测 3 个 radio 中哪些空闲(无已启用接口 且 无运行中的网卡)
#   2. 用 iw 在每个空闲 phy 上直接创建原始监听接口(hcxmon*, 随机MAC),
#      不写 /etc/config/wireless、不执行 wifi reload —— 现有WiFi零打扰;
#      有几个空闲就开几路, 并行抓包、各自跳频扫全信道(-F)
#   3. 退出/Ctrl-C 只删除本次创建的 hcxmon* 接口, 系统不留痕迹
#
# v2 加固:
#   - 运行锁: 防止双开(v2: 直接拒绝; v3 起改为自动优雅停止旧实例再开始新抓包, 见下)
#   - 智能残留清理: 仅当残留进程+接口同属本脚本(崩溃遗留)时才回收,
#     外部手动开的 hcxdumptool(无 hcxmon 接口)一律不碰并拒绝启动
#   - 启动自检: 每路抓包进程 3 秒后验活, 异常退出的自动摘除该路接口
#   - 无无线配置时明确报错而非误报"全部使用中"
#
# v3 改动:
#   - 输出文件按次区分: 每次运行生成 <接口前缀>_####.pcapng(按射频分别维护4位递增序号),
#     不再反复写同一个文件导致新旧抓包混在一起/可能丢上次数据(去掉了原来的 all_ 前缀)
#   - 新增 HUP 陷阱: 直接关闭 SSH 终端(收到 SIGHUP)同样走优雅退出流程,
#     hcxdumptool 会被 TERM 优雅收尾、pcapng 文件尾正常补全、监听接口自动删除
#   - 再次运行时若发现上次抓包还活着(如关终端遗留的孤儿), 自动先 TERM 优雅停止并等它
#     收尾 pcapng, 再开始新抓包; TERM 后采用宽限轮询(每3秒查活, 最多12秒,
#     全部退出即提前继续), 超时才 KILL -9, 尽量不丢 pcapng 文件尾
#   - 多路并行输出归位: hcxdumptool 的刷屏输出(全屏实时表格/状态行)按路写入各自日志
#     cap/run_<接口>_<序号>.log; 终端由脚本以 REFRESH_SECS 秒/帧 清屏重绘"多路实时视图"
#     (每路: 当前信道 + 已抓字节 + 最近捕获的AP/客户端行), 多路同屏显示、互不覆盖,
#     每路显示行数随路数自适应(2路9行/3路5行/4路3行), 保证一屏放下
#
# v3.1 修复(2026-09-01, 从 r6220 单路轮询版踩坑经验移植, 已实机验证):
#   - next_cap_file 脱前导零后再算术: busybox ash 的 $(( )) 把 "0008" 当非法八进制,
#     算术错误对该 ash 致命, 命令替换子shell整体死亡 -> 函数返回空路径
#     (0001..0008 正常, 第9次调用起全空) -> 空 -w 启动 hcxdumptool 不产文件
#   - 启动前空输出路径防御: OUT 为空即摘除该路接口并跳过, 不再带空 -w 傻等
#
# v3.2 修复(2026-09-03, 兼容 R6220 busybox ash):
#   - mac_name() 用 awk srand 替代 $RANDOM: R6220 的 busybox ash 不支持 $RANDOM,
#     返回空导致算术语法错误; awk srand 在两台设备上均可用
# ============================================================
red='\e[91m'
green='\e[92m'
yellow='\e[1;33m'
magenta='\e[95m'
cyan='\e[96m'
none='\e[0m'

CREATED_IFS=""              # 本次创建的监听接口名单(hcxmon*)
CAP_DIR="/root/cap"
LOCK="/tmp/.hcx_v3.lock"
PIDS=""                     # 本次启动的抓包进程PID
GRACE_POLL_SECS=3           # TERM 后每多少秒轮询查活一次
GRACE_MAX_POLLS=5           # 最多轮询查活几次 (3s x 5 = 15s 耐心); 全部退出即提前结束
REFRESH_SECS=1              # 实时多路视图刷新间隔(秒/帧)

#依赖检查(兼容 opkg/apk 两种包管理时代, 直接看二进制)
#hexdump 也在内: mac_name() 用它拼随机MAC, 缺失会导致随机MAC生成失败
for c in hcxdumptool iw ip hexdump
do
    if ! command -v ${c} >/dev/null 2>&1
    then
        echo -e "${red}缺少工具: ${c}, 请先安装后再运行本脚本${none}" && exit
    fi
done

#生成随机的热点名+MAC前缀列表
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
HUAWEI-nova-5-Pro@44:D7:91
HUAWEI-P40@32:2A:7D
vivo-Z6@8E:13:A4
vivo-Y83A@20:F7:7C
EOF
}

#随机取一个热点名并拼出完整随机MAC (v3.2: 用 awk srand 一步均匀取行号, 兼容 R6220 无 $RANDOM 的 busybox ash)
#v3.3: 补格式兜底重试(移植自 r6220): 行格式异常时先提示再重试取行, 上限100次, 仍失败才明确报错退出
mac_name() {
    test ! -e /etc/config/scp/mac.txt && echo -e "${red}没有找到mac地址列表${none}" && exit
    get_random_num=$(cat /etc/config/scp/mac.txt | wc -l)
    if [ "${get_random_num}" = "0" ]
    then
        echo -e "${red}mac地址列表为空, 请检查列表${none}" && exit
    fi
    num=1
    while true
    do
        # 均匀随机取 1..N 行 (R6220 busybox ash 不支持 $RANDOM, 用 awk srand 代替)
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

#[核心] 检测空闲射频: 该 radio 下没有任何"已启用"的接口, 且运行时没有它的网卡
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

#[v3] TERM 后宽限轮询: 每 GRACE_POLL_SECS 秒检查一次, 传入的进程全部退出则提前返回;
#     超过 GRACE_MAX_POLLS 次仍存活的进程, 统一 KILL -9 兜底
all_dead() {
    for p in "$@"
    do
        kill -0 "${p}" 2>/dev/null && return 1   # 任何一个还活着 -> 未全部退出
    done
    return 0
}
finish_with_grace() {
    # 没有需要等待的进程时直接返回, 避免各类正常/出错退出白等一轮轮询
    if [ "$#" -eq "0" ]
    then
        return 0
    fi
    # 先查一次: 进程早已自退(如抓包自然结束)就不等待, 立即返回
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

#[v2] 智能残留处理:
#  - 外部抓包进程在跑(没有 hcxmon 接口) -> 不是本脚本的, 拒绝启动且绝不触碰
#  - 本脚本崩溃遗留(进程+hcxmon 同在, 或仅剩 hcxmon) -> 回收后继续
sweep_stale_ifaces() {
    # [FIX] 精确匹配真实抓包进程('hcxdumptool -i'), 避免把含脚本文件名的父进程误判为外部进程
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
        # 只杀命令行涉及 hcxmon 的进程, 避免误伤其他接口上的外部抓包
        # [v3] 先 TERM 优雅补全 pcapng, 然后宽限轮询等它退出, 超时才 KILL -9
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
        echo -e "${cyan}已创建: ${r}(band:${band}) -> 接口[${name}] 随机MAC[${wlan_mac}] 热点名[${host_name}]${none}"
    else
        iw dev ${name} del >/dev/null 2>&1
        echo -e "${red}${r}(phy${idx}) 创建监听接口失败, 已跳过该射频${none}"
    fi
    sleep 1
}

# ---------------- 命名: hcxmon_radio<idx>_<4位补零序号>.pcapng ----------------
# 按接口/射频维护独立序号, 不依赖系统时间(无RTC的路由器重启后时间可能不准/重复, 时间戳会撞名覆盖)。
# 每个射频从 cap 目录里已有"该射频前缀"的最大序号继续 +1(4位补零 0001/0002/...), 任意长度数字都能扫到,
# 超过 9999 自动变 5 位, 重启多少次都不撞名、不覆盖旧包。
# $1 = 监听接口名(如 hcxmon2) -> 前缀 hcxmon_radio2 -> 输出 ${CAP_DIR}/hcxmon_radio2_<下一个序号>.pcapng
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
        # [FIX 2026-09-01] 先脱前导零再比较/算术: busybox ash 的 $(( )) 把 "0008" 当非法
        # 八进制, 直接 arithmetic syntax error 且对该 ash 致命(实测: 命令替换子shell整体
        # 死亡, 函数返回空 -> 空 -w 启动 -> 抓包不产文件). 曾致 r6220 单路轮询版
        # "第9轮起卡死不产文件"; 本脚本同样中招(0001..0008 正常, 第9次调用起返回空)。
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

#[v2] 启动自检: 与 PIDS 一一对应验活, 异常退出的进程对应接口一并摘除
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

#清理: 先TERM让hcxdumptool优雅收尾(补全pcapng文件尾), 再宽限轮询等它退出
#      (全部退出即提前继续, 超时才 KILL -9);
#      只杀本脚本启动的进程(不误伤外部手动开的), 只删本次创建的接口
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

mkdir -p "${CAP_DIR}"
test ! -e /etc/config/scp/mac.txt && mac_addr

#[v3] 运行锁+接管上次实例: 上次抓包还活着 -> 先 TERM 优雅停止等它收尾, 再开始新抓包
if [ -f "${LOCK}" ]
then
    OPID=$(cat "${LOCK}" 2>/dev/null)
    if [ -n "${OPID}" ] && kill -0 "${OPID}" 2>/dev/null
    then
        # 匹配脚本族名(hcxdumptool_*), 兼容版本命名改动(v3/v4/年份等)与任意部署名
        if grep -aq "hcxdumptool_" /proc/${OPID}/cmdline 2>/dev/null
        then
            echo -e "${yellow}发现上次抓包仍在运行(PID:${OPID}), 先优雅停止等它收尾 pcapng...${none}"
            # TERM 触发上次实例的 trap -> cleanup_capture: TERM hcxdumptool 补全pcapng -> 删接口 -> 删锁
            kill -TERM "${OPID}" >/dev/null 2>&1
            n=0
            while [ "${n}" -lt "20" ]
            do
                kill -0 "${OPID}" 2>/dev/null || break
                sleep 1
                let n=n+1
            done
            if kill -0 "${OPID}" 2>/dev/null
            then
                echo -e "${red}上次实例 20 秒内未退出, 强制结束${none}"
                kill -9 "${OPID}" >/dev/null 2>&1
                sleep 2
            fi
            echo -e "${yellow}上次抓包已停止收尾, 开始本次抓包${none}"
        else
            echo -e "${yellow}锁内 PID(${OPID}) 不是本脚本进程, 视为失效锁直接清理(不触碰该进程)${none}"
        fi
    else
        echo -e "${yellow}清理失效的运行锁...${none}"
    fi
    rm -f "${LOCK}" >/dev/null 2>&1
fi
echo $$ > "${LOCK}"

#[v3] 统一出口: INT/TERM/HUP(直接关SSH终端) 走130码; 正常退出保留原退出码; 任何出口都清理一次(幂等)
#     CLEANING 重入保护: 清理期间再按一次信号立即退出、不重复清理(避免连按Ctrl-C反复等待)
#     信号路径的退出码(130)由 EXIT 陷阱原样透传, 不再二次清理/二次等待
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

sweep_stale_ifaces

detect_idle_radios
echo ""
echo -e "${yellow}射频使用情况:${none}"
echo -e "  使用中:${BUSY_RADIOS:-无}"
echo -e "  空闲的:${IDLE_RADIOS:-无}"
echo ""

if [ -z "${IDLE_RADIOS}" ]
then
    echo -e "${red}当前 ${RADIO_COUNT} 个射频全部在使用中(发射或接收)。${none}"
    echo -e "${red}为不影响你现有的WiFi, 本脚本不会占用它们。${none}"
    echo -e "${red}请先停用一个(例如把某个不用的接收接口设为禁用)再运行本脚本。${none}"
    exit 0
fi

#在每个空闲 radio 上创建原始监听接口(有几个空闲就开几路)
for r in ${IDLE_RADIOS}
do
    create_raw_monitor "${r}"
done

if [ -z "${CREATED_IFS}" ]
then
    echo -e "${red}没有任何监听接口创建成功, 退出。${none}"
    exit 1
fi

#每个监听接口并行启动一路抓包(hcxdumptool 6.3.x: -w 输出, -F 全频段跳频)
#v3: 输出文件按接口名(射频)分别维护4位递增序号(hcxmon_radio<idx>_####.pcapng), 每次运行各写各的, 不覆盖不混包
#v3: hcxdumptool 自身的刷屏输出(能力探测/频段表/循环状态)重定向进 cap/run_<接口>_####.log, 终端只留简洁提示
echo ""
PIDS=
OUT_FILES=
RUNLOGS=
for drv in ${CREATED_IFS}
do
    OUT=$(next_cap_file "${drv}")
    # [FIX 2026-09-01] 防御: 输出路径为空(序号算术异常/目录异常等), 绝不能带空 -w 启动
    # hcxdumptool —— 进程活着但不产任何 pcapng, 实时视图永远 0 B, 形同卡死。
    # 直接摘除该路接口并从名单移除后跳过, 其余路不受影响。
    if [ -z "${OUT}" ]
    then
        echo -e "${red}${drv} 生成输出路径失败(空), 已删除该接口并跳过这一路, 避免空 -w 启动${none}"
        iw dev ${drv} del >/dev/null 2>&1
        NEW_IFS=
        for d in ${CREATED_IFS}
        do
            [ "${d}" = "${drv}" ] || NEW_IFS="${NEW_IFS} ${d}"
        done
        CREATED_IFS=${NEW_IFS# }
        continue
    fi
    # 日志序号取自输出文件尾部的数字部分(0001), 不重复带 radio 编号
    seqpart=$(basename "${OUT}" | sed -n 's/^.*_\([0-9][0-9]*\)\.pcapng$/\1/p')
    LF="${CAP_DIR}/run_${drv}_${seqpart}.log"
    OUT_FILES="${OUT_FILES} ${OUT}"
    RUNLOGS="${RUNLOGS} ${LF}"
    # 用动态变量按接口名记录本次输出/日志, 供实时视图与收尾取用
    eval "OUTPK_${drv}=\"${OUT}\""
    eval "LFPK_${drv}=\"${LF}\""
    hcxdumptool -i ${drv} -w ${OUT} -F >> "${LF}" 2>&1 &
    PIDS="${PIDS} $!"
    echo -e "${green}抓包已启动: ${drv} -> ${OUT} (PID:$!)${none}"
done

#[v2] 验活: 3秒后确认每路都活着, 死掉的那路连接口一起摘除
sleep 3
verify_captures
if [ -z "${CREATED_IFS}" ]
then
    echo -e "${red}所有抓包进程均未能运行, 全部清理后退出。${none}"
    exit 1
fi

echo ""
echo -e "${magenta}正在并行抓包(${CREATED_IFS})... 每 ${REFRESH_SECS} 秒一帧实时视图, 按 Ctrl-C 停止并自动清理(不影响你的WiFi配置)${none}"
echo -e "${magenta}hcxdumptool 明细输出已存入: ${CAP_DIR}/run_<接口>_####.log (每路各一)${none}"
echo ""

#等待抓包结束: 每 REFRESH_SECS 秒清屏重绘"多路实时视图"
#      每路显示: 当前信道(SCAN-FREQUENCY 行, 用 sed 剥掉行首控制符) + 已抓字节 + 最近 AP/客户端行
#      (AP/客户端行本身是干净文本, 控制符只出现在表头行, 因此无需通用剥码器)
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