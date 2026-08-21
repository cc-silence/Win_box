class Command:
    set_apt_config = """
"Acquire::http::proxy \"${proxy}\";"
"Acquire::https::proxy \"${proxy}\";"
"""

    read_ufw = """
    passwd=$0
    port=$1
    res=$(echo "${passwd}" | sudo -S ufw enable | echo "${passwd}" | sudo -S ufw status | grep ${port} | grep 'OUT')
    echo ${res}
    """

    create_dir = """
    password=$0
    path=$1
    user=`whoami`
    echo "${password}" | sudo -S which
    sudo mkdir -p "${path}"
    sudo chmod 755 -R "${path}"
    sudo chown ${user}:${user} -R "${path}"
    """

    # 使用boot引导的内核，这样更新完内核后能看出区别
    kernel_version = """
    # uname -r
    ls -l /boot/initrd.img  2>/dev/null|grep -Eo [0-9.]+-[0-9]+
    """

    #sigtool -i "$path" 2>/dev/null
    virus_version = """
    head -c 64 "%s" |awk -F ':' '{print $3}'
    """
