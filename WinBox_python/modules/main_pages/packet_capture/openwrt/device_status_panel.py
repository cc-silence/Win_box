"""OpenWrt 设备探测结果展示。"""

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class DeviceStatusPanel(QWidget):
    """显示设备版本、架构、频段、内存、存储和 SFTP 状态。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("captureDeviceStatusPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.value_label = QLabel("尚未连接 OpenWrt。", self)
        self.value_label.setObjectName("captureDescription")
        self.value_label.setWordWrap(True)
        layout.addWidget(self.value_label)

    def apply_snapshot(self, snapshot):
        """根据快照更新设备摘要，不执行任何探测。"""

        device = snapshot.device
        if snapshot.connection_state.value != "connected":
            self.value_label.setText(snapshot.connection_detail or "尚未连接 OpenWrt。")
            return
        radios = ", ".join(r.name for r in device.radios) or "未知"
        memory = "未知" if device.free_memory_mb is None else f"{device.free_memory_mb} MB 可用"
        storage = "未知" if device.free_storage_mb is None else f"{device.free_storage_mb} MB 可用"
        self.value_label.setText(
            f"系统版本：{device.version or '未知'}\n"
            f"固件目标：{device.target or '未知'}\n"
            f"CPU 架构：{device.architecture or '未知'}\n"
            f"软件包架构：{device.package_architecture or '未知'}\n"
            f"包管理器：{device.package_manager or '未知'}\n"
            f"内核：{device.kernel_version or '未知'}\n"
            f"无线设备：{radios}\n"
            f"内存：{memory}\n存储：{storage}\n"
            f"SFTP：{'可用' if device.sftp_available else '未知/不可用'}"
        )
