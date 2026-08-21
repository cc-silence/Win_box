import os
import re
import traceback


def ps_kill(kill_pid, passwd, kill_child=True):
    """
    杀死指定进程包括其子进程
    :param kill_pid: 结束进程的pid
    :param passwd: 密码，需要root权限
    :param kill_child: 是否杀死子进程 默认启用
    """

    # 此处针对密码转义了，外面传进来的密码就不要转义
    passwd = passwd.replace("'", "'\"'\"'")  # 在bash中单引号中不能再有单引号，但可以用这种包裹的方法

    cur_pid = os.getpid()
    if kill_child:
        process_tree = os.popen('pstree -p %d' % kill_pid).read()
        pids = re.findall(r'\((\d+)\)', process_tree)
    else:
        pids = [kill_pid]
    for pid in reversed(pids):
        if pid == cur_pid:
            continue
        try:
            os.popen("""echo '%s'|sudo -S kill 9 %s""" % (passwd, pid)).read()
        except Exception:
            traceback.print_exc()
