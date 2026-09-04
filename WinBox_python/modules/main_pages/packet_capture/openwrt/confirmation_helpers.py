"""OpenWrt 抓包风险确认弹窗入口。"""

from PySide6.QtWidgets import QDialog

from modules.common_widgets.common_dialogs import ConfirmDialog


def confirm_host_fingerprint(parent, host, port, key_type, fingerprint):
    """在主线程确认首次 SSH 主机指纹。

    参数：parent 是抓包页面；host/port 是目标；key_type/fingerprint 是远端公钥摘要。
    返回值：`(accepted, False)`；accepted 表示用户明确点击“信任并连接”。是否长期保存
    由 SSH 设置页的“保存此设备的主机指纹”复选框决定，避免同一偏好出现两个开关。
    副作用：显示 WinBox 无边框模态弹窗，不写配置、不连接网络。
    """

    dialog = ConfirmDialog(
        "确认 OpenWrt 主机指纹",
        "这是 WinBox 第一次连接此路由器。请确认下面的 SSH 主机指纹属于你的设备。\n\n"
        f"设备：{host}:{port}\n"
        f"公钥类型：{key_type or '未知'}\n"
        f"SHA256 指纹：{fingerprint}\n\n"
        "是否保存该指纹由 SSH 设置页的“保存此设备的主机指纹”决定。已保存的指纹发生"
        "变化时，WinBox 会阻止连接。",
        parent,
        yes_text="信任并连接",
        no_text="取消",
    )
    accepted = dialog.exec() == QDialog.Accepted
    return accepted, False
