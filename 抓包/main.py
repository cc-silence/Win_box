import sys

from PySide6.QtWidgets import QTabWidget

from application import Application

try:
    import resources_rc  # noqa: F401
except ImportError:
    pass


def main():
    app = Application(sys.argv)

    tabs = QTabWidget()
    tabs.setWindowTitle("抓包工具")
    tabs.resize(1200, 800)

    try:
        from modules.ui_manager.network_manager.packet_capture.ubuntu.ubuntu_ui.ubuntu_widget import UbuntuPmkidInterface
    except ImportError as exc:
        UbuntuPmkidInterface = None
        print(f"Mint抓包界面加载失败: {exc}")

    from modules.ui_manager.network_manager.packet_capture.openwrt.openwrt_ui.openwrt_interface import (
        OpenwrtRouterPacketCaptureInterface,
    )

    if UbuntuPmkidInterface:
        tabs.addTab(UbuntuPmkidInterface(), "Mint抓包")
    tabs.addTab(OpenwrtRouterPacketCaptureInterface(), "路由器抓包")

    tabs.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
