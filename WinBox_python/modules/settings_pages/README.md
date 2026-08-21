# 设置窗口公共组件和样式说明

这个目录放设置窗口专用页面、弹窗和公共 UI helper。后续新增设置页面或设置弹窗时，先看本文档和 `settings_widgets.py`，不要在单个页面里重复手写按钮、输入框、缩放行等样式结构。

## 样式存放位置

- 控件创建和 objectName 统一放在 `modules/settings_pages/settings_widgets.py`。
- 弹窗表单行 helper 放在 `modules/settings_pages/dialog_form_helpers.py`。
- 亮色设置窗口 QSS 放在 `themes/settings_partials/settings_light.qss`。
- 深色设置窗口 QSS 放在 `themes/settings_partials/settings_dark.qss`。
- 缩放相关字体和尺寸补丁放在 `modules/ui_scale_manager.py`。

## 新页面使用规则

- 新增设置页前，先复用 `settings_widgets.py` 里的 helper。
- Python 代码只负责结构、状态和 objectName，不在页面里直接写颜色、边框、背景。
- 视觉样式统一写到 `settings_light.qss` 和 `settings_dark.qss`。
- 如果需要新增一种按钮、输入框或列表样式，先定义语义 objectName，再补明暗两套 QSS。
- 不要继续把所有按钮都写成 `settingsOkBtn`；它只作为旧代码兼容保留。

## 通用文字按钮

使用 `create_settings_button(text, parent, role="primary")` 创建设置窗口文字按钮。

可用 role：

- `primary`：主操作，例如确定、保存、应用、新增。
- `secondary`：次操作，例如取消、关闭。
- `toolbar`：工具栏操作，例如导入、导出、帮助、打开文件夹。
- `danger`：危险操作，例如删除、清空、覆盖。

调用示例：

```python
from .settings_widgets import create_settings_button

save_btn = create_settings_button("保存", parent, "primary")
cancel_btn = create_settings_button("取消", parent, "secondary")
delete_btn = create_settings_button("删除", parent, "danger")
```

对应 QSS objectName：

- `settingsPrimaryButton`
- `settingsSecondaryButton`
- `settingsToolbarButton`
- `settingsDangerButton`

这些样式统一维护在 `themes/settings_partials/settings_light.qss` 和 `settings_dark.qss`。

弹窗底部“确定/取消”按钮使用 `create_dialog_ok_cancel_buttons(parent)` 创建。

适合场景：

- `FramelessDialog` 子类的底部按钮区。
- 需要标准 88x32 尺寸的确定/取消按钮。
- 需要统一 primary/secondary 样式，但信号连接由弹窗自己决定。

调用示例：

```python
ok_button, cancel_button = create_dialog_ok_cancel_buttons(self)
ok_button.clicked.connect(self._accept)
cancel_button.clicked.connect(self.reject)
```

这个 helper 只创建按钮，不自动加入布局，也不自动连接信号。

## 设置页骨架

使用 `create_settings_scroll_page(parent, spacing=18, margins=(4, 4, 16, 4))` 创建普通设置页滚动骨架。

返回值：

- `page`：`BounceScrollArea` 页面控件，构建完成后直接返回给 `SettingsWindow`。
- `container`：objectName 为 `settingsPage` 的内容容器。
- `layout`：页面纵向布局，页面内容添加到这里。

调用示例：

```python
page, container, layout = create_settings_scroll_page(window.pages)
layout.addWidget(create_settings_page_title("下载设置", container))
return page
```

适合场景：普通滚动设置页，例如全局设置、代理设置、下载设置、更新设置。

不适合场景：软件配置列表这类自带树控件和复杂拖拽结构的非滚动页面。

## 缩放控制行

使用 `create_scale_control_row(...)` 创建“标签 + 滑杆 + 数字输入框 + 单位”的控制行。

适合场景：

- 界面缩放。
- 列表缩放。
- 字体尺寸。
- 以后新增类似百分比或数值调节项。

这个 helper 会统一：

- 标签宽度。
- 行间距。
- `SnappingSlider`。
- 数字输入框宽度和右对齐。
- 单位标签宽度。
- tooltip。
- 控件 objectName。

对应 objectName：

- `settingsScaleLabel`
- `settingsScaleSlider`
- `settingsScaleSpinBox`
- `settingsScaleSuffixLabel`

## 图标工具按钮

使用 `create_tool_button(icon_path, parent)` 创建设置页里的小图标按钮。

适合场景：

- 选择文件。
- 选择文件夹。
- 添加项。
- 打开路径。

对应 objectName：`settingsToolButton`。

软件配置树右侧专用操作按钮使用 `create_tree_action_button(icon_path, parent, tooltip="")`。

对应 objectName：`settingsTreeActionButton`。

不要在页面里手写 `QToolButton + setFixedSize()`；普通小工具按钮和树操作按钮尺寸不同，必须走对应 helper。

## 输入框命名约定

旧 objectName 仍在 QSS 中保留兼容：

- `pathInput`
- `proxyInput`
- `themeCombo`

新增或修改设置页时优先使用语义 helper：

- 路径输入：调用 `setup_path_input()`，对应 `settingsPathInput`。
- 代理输入：调用 `setup_proxy_input()`，对应 `settingsProxyInput`。
- 普通名称输入：调用 `setup_name_input()`，对应 `settingsNameInput`。
- 多行规则或代码输入：调用 `setup_code_input()`，对应 `settingsCodeInput`。

不要在新代码里继续直接写 `pathInput` 或 `proxyInput`。旧名字只用于兼容历史代码和 QSS 过渡。

## 弹窗路径输入

下载项编辑这类弹窗中，使用 `create_dialog_path_input(parent, button_text, placeholder="", tooltip="")` 创建“路径输入框 + 浏览按钮”。

返回值：

- `line_edit`：已经调用 `setup_path_input()` 的路径输入框。
- `button`：已经使用 toolbar 样式的浏览按钮。

调用示例：

```python
line_edit, button = create_dialog_path_input(form_frame, "选择脚本")
section.addLayout(path_row(self, "获取脚本", line_edit, button))
button.clicked.connect(self._choose_script)
```

这个 helper 只创建控件，不自动连接按钮点击逻辑。选择文件、选择文件夹、选择脚本等行为仍由对应弹窗自己的资源选择器负责。

## 维护限制

- 不要在页面文件里直接 `setStyleSheet()` 写颜色，除非是临时调试。
- 不要为了减少几行代码过度抽象；只有会重复出现、职责清楚的结构才抽 helper。
- 修改公共 helper 后，至少编译使用它的页面和 `settings_window.py`。
- 修改 QSS 后，要同时检查亮色和深色主题。
