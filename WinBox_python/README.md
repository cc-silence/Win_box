# WinBox - Windows 常用工具箱

WinBox 是基于 PySide6 开发的 Windows 常用功能工具箱。

## 项目说明

建议环境：

- Python 3.10
- PySide6 6.3.0

当前已确认本机 Python 环境可以正常导入 PySide6。

## 运行方式

在 `winbox_python` 目录下运行：

```console
python main.py
```

## High DPI 说明

Qt Widgets 对高 DPI 的支持不够理想，系统缩放超过 100% 时可能出现字体或界面缩放问题。

项目入口中使用下面配置固定 Qt 字体 DPI：

```python
os.environ["QT_FONT_DPI"] = "96"
```

## 编译方式

Windows 下可使用 pyinstall 编译：

```console
python setup.py build
```

## 项目目录说明

### main.py

应用入口文件，主要负责：

- 创建 `QApplication`
- 创建主窗口
- 加载 `Ui_MainWindow`
- 设置窗口标题和图标
- 绑定左侧菜单按钮
- 初始化界面功能

### main.ui

Qt Designer 的界面工程文件。如果后续使用 Qt Designer 修改界面，可以从这里编辑。

### resources.qrc

Qt 资源配置文件。图片、图标等资源可以先添加到这里，再通过 `pyside6-rcc` 编译成 Python 资源文件。

### resources_rc.py

由 `resources.qrc` 编译生成的资源文件，一般不手动修改。

生成命令示例：

```console
pyside6-rcc resources.qrc -o resources_rc.py
```

### setup.py

cx_Freeze 打包配置文件，用于把 Python 应用编译成 Windows 可执行程序。

### themes/

QSS 样式文件目录。后续建议把界面样式尽量放在独立 `.qss` 文件中，不要长期写死在 `ui_main.py` 里。

### modules/

主程序模块目录。

### modules/ui_main.py

由 Qt Designer 的 `.ui` 文件生成的界面结构代码，主要负责：

- 创建控件
- 设置布局
- 设置默认文字
- 设置部分样式
- 建立页面堆栈

注意：这是生成文件，后续如果重新从 `.ui` 编译，里面的手动修改可能会被覆盖。

### modules/ui_functions.py

界面行为相关函数，主要负责：

- 最大化 / 还原窗口
- 菜单展开 / 收起动画
- 左右扩展面板动画
- 菜单选中样式
- 自定义标题栏
- 窗口拖动和缩放

### modules/app_settings.py

界面全局设置，主要包括：

- 是否启用自定义标题栏
- 菜单宽度
- 左右扩展面板宽度
- 动画时间
- 菜单选中样式

### modules/app_functions.py

应用级功能函数。当前主要用于主题样式修正，后续可以逐步调整为 WinBox 自己的应用功能模块。

### widgets/

自定义控件目录。当前主要包含自定义窗口缩放拖拽区域，用于无边框窗口的边缘拖动缩放。

### images/

图片和图标资源目录。后续 WinBox 的功能图标、软件图标、界面图片都可以放在这里，再通过 Qt 资源系统引用。

## 后续开发方向



## 日志要求

后续日志系统需要能完整追踪：

- 用户点击了哪个软件
- 调用了哪个获取链接脚本
- 脚本返回了什么版本和下载链接
- 使用的是直连还是代理
- aria2 创建了哪个任务
- 下载进度、失败原因、重试记录
- 直连失败后是否使用代理重试

日志需要支持导出，方便用户把问题日志发回来排查。
