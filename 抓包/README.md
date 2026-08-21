# 抓包功能移植目录

这个目录从原项目的“网络管理”功能中拆出了抓包相关代码。

## 入口

- `main.py`: 独立启动入口，提供两个页签：
  - `Mint抓包`
  - `路由器抓包`

运行：

```bash
python main.py
```

## 主要代码

- `modules/ui_manager/network_manager/packet_capture/`: 抓包核心代码和界面逻辑
- `QtUI/network_packet_capture/`: Mint/Ubuntu 抓包界面生成文件
- `QtUI/opwrt_packet_capture/`: OpenWrt/路由器抓包界面生成文件
- `preset/NetworkManager/`: 抓包功能使用的预置包资源

## 依赖代码

- `mlib/`: 原项目公共工具库
- `utils.py`: 原项目公共工具类，抓包功能会读取密码、路径、系统类型等状态
- `message.py`: 原项目消息弹窗封装
- `shutdown.py`: `message.py` 的重启/关机动作依赖
- `password.py`: `utils.py` 的权限密码处理依赖
- `shell_command.py`: `utils.py` 的命令封装依赖
- `_globals.py`: 原项目全局路径配置
- `resources_rc.py`: Qt 资源文件，提供图标等资源
- `modules/configs/network_manager.py`: 抓包上下文依赖的配置类
- `QtPlus/`: 抓包界面依赖的自定义 Qt 控件
- `QtUI/dir_select_widget_ui.py`: `QtPlus.MyWidget` 依赖的目录选择控件 UI

## 注意

当前代码保留了原项目的导入路径，例如：

```python
from modules.ui_manager.network_manager.packet_capture...
```

所以目录结构也保持了 `modules/ui_manager/network_manager/packet_capture`，这样可以减少改动并优先保证可迁移。后续如果要变成完全独立的新包，可以再统一重写导入路径。

## 当前验证结果

在当前 Windows 环境下已验证：

- `joblib.context` 可以导入
- `openwrt.openwrt_ui.openwrt_interface` 可以导入
- `main.py` 语法检查通过
- `ubuntu.ubuntu_ui.ubuntu_widget` 在 Windows 下不能导入，因为依赖 Linux 专用模块 `fcntl`

因此 `main.py` 会捕获 Mint 抓包界面的导入错误；在 Windows 下仍可加载路由器抓包界面，在 Linux 下再使用 Mint/Ubuntu 本机抓包功能。
