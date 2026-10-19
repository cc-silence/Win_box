from modules.common_widgets.spin_box import CommonDoubleSpinBox as QDoubleSpinBox
from PySide6.QtWidgets import (
    QCheckBox,
    QLineEdit,
)

from .settings_widgets import (
    add_grid_row,
    add_grid_separator,
    create_hint_label,
    create_path_row,
    create_separator,
    create_settings_grid,
    create_settings_scroll_page,
    create_settings_section_title,
    create_spin_box,
    create_tool_button,
    set_control_tooltip,
    setup_path_input,
    setup_proxy_input,
)


def build_download_page(window):
    """创建设置窗口里的“下载设置”页面。

    主要作用：编辑下载目录、aria2 基础参数和 aria2 RPC 参数；真正下载、队列和进度显示由
    下载模块执行，不在本页面直接启动下载。
    输入参数：window 是 SettingsWindow，提供配置对象、缩放管理器和后续保存时需要读取的控件引用。
    返回值：BounceScrollArea 页面控件。
    副作用：会把控件挂到 window 上，便于 SettingsWindow 加载、保存和连接信号；不直接写配置文件。
    """

    page, container, layout = create_settings_scroll_page(window.pages)

    window.download_dir_input = QLineEdit(container)
    setup_path_input(window.download_dir_input, False)
    window.download_dir_button = create_tool_button(":/icons/images/icons/cil-folder-open.png", container)
    window.use_aria2 = QCheckBox("启用 aria2 下载", container)
    window.aria2_path_input = QLineEdit(container)
    setup_path_input(window.aria2_path_input, False)
    window.aria2_path_button = create_tool_button(":/icons/images/icons/cil-file.png", container)
    window.max_concurrent_downloads = create_spin_box(1, 32, container)
    window.max_connection_per_server = create_spin_box(1, 32, container)
    window.split_count = create_spin_box(1, 64, container)
    window.max_overall_download_limit_mbps = QDoubleSpinBox(container)
    window.max_overall_download_limit_mbps.setRange(0.0, 10_000.0)
    window.max_overall_download_limit_mbps.setDecimals(2)
    window.max_overall_download_limit_mbps.setSingleStep(0.1)
    window.max_overall_download_limit_mbps.setSuffix(" MB/s")
    window.retry_times = create_spin_box(0, 99, container)
    window.retry_interval = create_spin_box(0, 3600, container)
    window.auto_download_after_check = QCheckBox("检测完自动下载", container)
    window.auto_download_after_check.setToolTip("开启后，检测到可下载版本会倒计时 10 秒自动下载；关闭后只显示下载按钮，由你手动开始。不会停止已经开始的下载。")
    window.resume_download = QCheckBox("启用断点续传", container)
    window.gradual_file_allocation = QCheckBox("兼容模式：下载文件逐步增长", container)
    window.gradual_file_allocation_hint = create_hint_label(
        "兼容模式当前有效参数：单任务、单连接、单分片。总下载限速最高 3 MB/s；"
        "填写 0 到 3 MB/s 时按填写值执行，0 或超过 3 MB/s 时按 3 MB/s 执行。",
        container,
    )
    window.gradual_file_allocation_hint.hide()
    window.download_dir_input.setToolTip("软件下载文件默认保存的位置。建议使用用户 Downloads 目录，换电脑后也能自动识别。")
    window.download_dir_button.setToolTip("选择软件下载保存目录。")
    window.use_aria2.setToolTip(
        "aria2 支持多线程、断点续传和重试，推荐开启。关闭后后续会使用 Python 备用下载逻辑。"
    )
    window.aria2_path_input.setToolTip(
        "aria2c.exe 的位置。默认随 WinBox 放在 bin/aria2/aria2c.exe，普通用户不需要修改。"
    )
    window.aria2_path_button.setToolTip("选择 aria2c.exe。只有你自己替换 aria2 程序时才需要使用。")
    set_control_tooltip(window.max_concurrent_downloads, "同时下载几个任务。数值越大占用网络和磁盘越多，推荐 3。")
    set_control_tooltip(window.max_connection_per_server, "单个文件对同一服务器建立的连接数。太大可能被服务器限速或拒绝，推荐 8。")
    set_control_tooltip(window.split_count, "单个文件拆成几个分片下载。通常和单文件连接数接近即可，推荐 8。")
    set_control_tooltip(window.max_overall_download_limit_mbps,
        "限制所有下载任务合计使用的最大下载速度，单位为 MB/s，允许输入小数。"
        "填 0 表示不限速；例如填 1.25 表示总速度不超过约 1.25 MB/s。"
        "保存后会立即均分到正在下载的任务，任务增减时会自动重新分配。"
        "兼容模式开启时最高按 3 MB/s 执行，填写 1.25 等较低数值仍会生效。"
    )
    set_control_tooltip(window.retry_times, "下载失败后自动重试的次数。网络不稳定时可以适当增大，推荐 3。")
    set_control_tooltip(window.retry_interval, "每次失败重试之间等待的秒数。太短可能连续失败，推荐 5。")
    window.resume_download.setToolTip("开启后支持断点续传，下载中断后可以从已完成部分继续，推荐开启。")
    window.gradual_file_allocation.setToolTip(
        "开启后，下载文件会随实际进度逐步增大，不会在下载开始时一次性预分配完整文件大小。"
        "同时强制使用单任务、单连接、单分片，并将总下载速度封顶为 3 MB/s。"
        "总下载限速填写 0 到 3 MB/s 时仍按填写值生效；填 0 或超过 3 MB/s 时按 3 MB/s 执行。\n\n"
        "建议在虚拟机、动态虚拟磁盘、机械硬盘、磁盘空间紧张，或下载、复制大文件时容易卡顿、"
        "死机、蓝屏的电脑上开启。\n\n"
        "开启后可降低开始时和下载过程中的磁盘写入压力，但下载速度会明显降低，大文件可能产生"
        "更多碎片，机械硬盘读取速度可能略受影响。磁盘稳定、追求大文件连续写入性能时，建议保持关闭。\n\n"
        "保存后在下一次启动下载引擎时生效，正在下载的任务不受影响。"
    )
    download_grid = create_settings_grid()
    row = 0
    row = add_grid_row(
        download_grid,
        row,
        "下载位置",
        create_path_row(window.download_dir_input, window.download_dir_button),
        window,
    )
    row = add_grid_row(download_grid, row, "", window.auto_download_after_check, window)
    row = add_grid_separator(download_grid, row, window)
    row = add_grid_row(download_grid, row, "", window.use_aria2, window)
    row = add_grid_row(
        download_grid,
        row,
        "aria2 路径",
        create_path_row(window.aria2_path_input, window.aria2_path_button),
        window,
    )
    row = add_grid_row(download_grid, row, "同时下载任务数", window.max_concurrent_downloads, window)
    row = add_grid_row(download_grid, row, "单文件连接数", window.max_connection_per_server, window)
    row = add_grid_row(download_grid, row, "单文件分片数", window.split_count, window)
    row = add_grid_row(download_grid, row, "总下载限速", window.max_overall_download_limit_mbps, window)
    row = add_grid_row(download_grid, row, "", window.resume_download, window)
    row = add_grid_row(download_grid, row, "", window.gradual_file_allocation, window)
    row = add_grid_row(download_grid, row, "", window.gradual_file_allocation_hint, window)
    row = add_grid_row(download_grid, row, "失败重试次数", window.retry_times, window)
    row = add_grid_row(download_grid, row, "重试间隔秒数", window.retry_interval, window)
    layout.addLayout(download_grid)
    layout.addWidget(create_separator(container))

    layout.addSpacing(4)
    advanced_title = create_settings_section_title("aria2 RPC 高级设置", container)
    layout.addWidget(advanced_title)

    window.rpc_enabled = QCheckBox("启用 aria2 RPC 控制", container)
    window.rpc_host = QLineEdit(container)
    window.rpc_port = create_spin_box(1, 65535, container)
    window.rpc_secret = QLineEdit(container)
    window.rpc_auto_start = QCheckBox("软件启动时自动启动 aria2", container)
    window.rpc_shutdown_on_exit = QCheckBox("退出软件时关闭 aria2", container)
    for line_edit in (window.rpc_host, window.rpc_secret):
        setup_proxy_input(line_edit, False)
    window.rpc_secret.setPlaceholderText("留空表示后续由程序自动生成")
    window.rpc_enabled.setToolTip(
        "RPC 让 WinBox 能控制 aria2 的暂停、继续、进度读取。后续下载队列需要它，推荐开启。"
    )
    window.rpc_host.setToolTip("aria2 RPC 监听地址。本机使用通常填 127.0.0.1，不建议暴露到公网。")
    set_control_tooltip(window.rpc_port, "aria2 RPC 端口。默认 6800，和其他程序冲突时再修改。")
    window.rpc_secret.setToolTip("RPC 密钥。留空时后续可由程序生成；手动填写可以提高本机接口安全性。")
    window.rpc_auto_start.setToolTip(
        "开启后 WinBox 启动时会自动启动 aria2。优点是下载队列可直接使用；缺点是会占用少量内存。"
    )
    window.rpc_shutdown_on_exit.setToolTip(
        "开启后退出 WinBox 时关闭由 WinBox 启动的 aria2，减少后台占用。正在下载时后续会提示确认。"
    )
    rpc_grid = create_settings_grid()
    row = 0
    row = add_grid_row(rpc_grid, row, "", window.rpc_enabled, window)
    row = add_grid_row(rpc_grid, row, "RPC 地址", window.rpc_host, window)
    row = add_grid_row(rpc_grid, row, "RPC 端口", window.rpc_port, window)
    row = add_grid_row(rpc_grid, row, "RPC 密钥", window.rpc_secret, window)
    row = add_grid_row(rpc_grid, row, "", window.rpc_auto_start, window)
    row = add_grid_row(rpc_grid, row, "", window.rpc_shutdown_on_exit, window)
    layout.addLayout(rpc_grid)
    layout.addWidget(create_separator(container))

    hint = create_hint_label(
        "下载配置写入 config/download.ini；aria2 建议随软件放在 bin/aria2/aria2c.exe。"
        "RPC 用于后续下载队列的暂停、继续和进度读取。",
        container,
    )
    layout.addWidget(hint)
    layout.addStretch()

    return page
