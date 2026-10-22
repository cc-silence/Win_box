# WinBox 公共控件说明

这个目录放跨窗口、跨功能可复用的公共控件。

新增界面、窗口、页面、弹窗前，先看这里是否已有可用控件。能复用就优先复用，不要在单个页面里重新写一套类似逻辑。

## 使用规则

- 输入框提示文字由 `input_appearance.install_input_appearance(app)` 在应用启动时统一接管，原生 `QLineEdit / QTextEdit / QPlainTextEdit`（含后建控件）自动生效。Qt 6.3 通过调色板事件维护提示色，复用明暗设置主题的弱化文字色；不改正文和输入内容、不启动计时器。普通路径输入使用界面字体，真正的代码编辑框保留等宽字体。
- 数字输入统一使用 `spin_box.py` 的 `CommonSpinBox` / `CommonDoubleSpinBox`，不要固定窄宽；整数、小数、范围和后缀均由原生 sizeHint 预留。小位数常用整数可调用 `set_compact_digits(2)` 并使用 Fixed 水平尺寸策略：只缩短预留宽度，较大当前值仍自动扩展，不限制合法范围。上下按钮样式唯一来源为 `themes/spin_box_light.qss` / `spin_box_dark.qss`，通过 `spin_box_stylesheet()` 在设置、弹窗与任务页加载。
- 右侧操作栏复用 `ActionScrollArea(content, parent)`，保留内容最小高度并在空间不足时竖向滚动；按钮文字决定所需栏宽，不能用固定高度强压整个面板。
- 弹窗标题关闭入口复用 `icon_button.WindowCloseButton`，由调色板选色、共享矢量图标绘制，不再使用不随缩放变化的背景位图。

- 跨窗口可复用的控件放在 `modules/common_widgets`。
- 只服务某个窗口或某类页面的控件，才放在对应模块目录。
- 新增公共控件后，必须同步补充本文档。
- 公共控件要写清楚中文注释，说明用途、调用方式和限制。
- 如果某种 UI 结构或交互逻辑会出现两次以上，优先考虑提取公共控件。
- 不为了复用过度抽象；职责清楚、未来还会用的东西才抽出来。

## ResizableListPanel

列表行高可复用 `SpacedItemDelegate`（或继承并保留业务绘制）；`minimum_row_height(view)` 为普通单行保留字体行距加 12 个基准像素，最低 32 个基准像素。表格使用固定行高时调用同一函数，不逐行扫描数据。整行选择表格可传入 `show_focus_rect=False`，仅隐藏单元格焦点虚线，不改变焦点、键盘选择或原生勾选行为。

源码：`modules/common_widgets/resizable_list_panel.py`。用于列表/表格下方紧贴拖动手柄的紧凑面板；字典设置、字典工具待处理列表和格式转换输入列表共用。

- `ResizableListPanel(view, parent=None, height=240)` 接管视图父对象；视图原有选择、拖放和按钮回调保持由调用方负责，按钮放在容器外原来的位置。
- 可用 `minimum_height` 指定本实例的最小列表高度；默认仍为 240，字典工具使用 200 并默认展示 220。调用页的配置标准化须使用相同边界，不能修改其他页面的默认值。
- `set_panel_height(value)` 静默回显，`panel_height` 读取显式列表高度；范围 240..2000 逻辑像素，默认 240，不含 7px 手柄。列表和手柄之间零间距。
- `heightChanged(int)` 只在一次有效拖动结束时通知；中途隐藏、禁用或失去鼠标抓取会取消并回到起始高度。页面使用独立配置字段，在加载、保存和标准化三处接线，不采集隐藏页面几何。
- 样式键为 `QWidget#resizableListHandle` / `:hover`，明暗定义见 `themes/page_partials/packet_capture_{light,dark}.qss`。新增调用方复用此结构与样式，不在各页复制手柄实现。
- `panel_height` 独立保存逻辑高度，不读取 `height()` 或 `minimumHeight()`；框架缩放或隐藏页面不应覆盖偏好。运行时只读是视图的业务许可，与容器高度调整独立；不要通过禁用整个视图阻止编辑，否则滚动条也会失效。
- 容器纵向按内容固定，横向可伸展；卡片返回的内容布局使用 6px 间距、零内边距，保留卡片外层边距。不要把外层布局当成列表内容布局。

## Checkbox Styles

公共来源：`themes/checkbox_light.qss` / `checkbox_dark.qss`，通过 `modules.dialog_theme.checkbox_theme_stylesheet(light)` 读取并追加到最终 QSS。同一规则覆盖 `QCheckBox::indicator` 与 `QAbstractItemView::indicator`，使用已有勾选图片、尺寸和三态颜色，不包含 `QMenu` 指示器。

多选下拉复用下方 `CommonComboBox` 与 `ComboPopupDelegate`，主题切换时刷新。模型 `Qt.CheckStateRole` 存储整数 0/1/2，事件由单一入口切换一次；不要复制页面专用 indicator QSS 或自绘勾选图标。

验收应比较弹出视图实际 indicator 的尺寸和选中/未选中图像，不能只检查模型值或 QSS 字符串。拖动涂选复用 `checkbox_paint.py` 的 `CheckboxPaintController(view, column=0, can_edit=..., on_finished=...)`；只读视图保持启用，由 `can_edit(index)` 和 item flags 拦截修改，页面另外保护 Delete、排序及右键操作。

## CommonComboBox

- 普通下拉框在首次展开或显式调用 `view()` 时才创建弹出列表和代理。未展开时主题仅保存状态；首次显示取当前主题和缩放。多选或自定义列表继续使用 `view()` / `setView()`，不改选择语义。

源码：`modules/common_widgets/combo_box.py`。普通下拉直接替换 `QComboBox`；多选控件继承它，只实现选择数据和事件，不再复制弹出列表绘制。

- 弹出列表尺寸和行间距唯一来源为 `themes/combo_popup.qss`，配色来自 `combo_popup_light.qss` / `combo_popup_dark.qss`。`combo_popup_stylesheet(light)` 同时组合公共复选框片段；下拉框勾选外框约 13px，表格勾选框仍为 16px。
- 主窗口、设置弹窗和抓包页主题入口统一追加该片段，普通 Qt 下拉框也使用相同弹出样式。`CommonComboBox` 为独立 popup 显式加载片段，通过 `set_light_theme(light)` 更新。
- `ComboPopupDelegate` 保留原生行内容，只解决 Qt 6.3 对 item-view 勾选样式的绕过，并补齐普通组合框代理的焦点留白。单选仍选中后关闭，多选由业务控件保持展开；通用类不读写配置。
- 页面可保留收起控件的宽度、对齐和功能，但不要在页面 QSS 中重写 popup 配色或 indicator 尺寸。修改公共片段后重启应用，再验证单选、多选及实际鼠标/空格勾选。
- 全局设置、软件项编辑、常用设置/命令、下载/更新居中选择、跑包设备/预设/完成动作及路由器工具均通过公共类创建（部分调用方使用 `CommonComboBox as QComboBox` 保留原局部名称）。替换 popup view 时使用公共 `setView()`，自动重接代理和主题，GPU 长名称列表的测量逻辑独立保留。
- 带勾选的行不再调用原生勾选绘制后遮盖；先关闭原生勾选特征，再只绘制一次公共 indicator。像素回归需确认勾选变化只发生在单个 indicator 区域，防止内边距导致方框与圆框叠画。

## AutoHideScrollBar

`AutoHideScrollBar` 是自动隐藏的垂直或水平滚动条。

- 平时只保留滚动条占位，不绘制滑块，避免内容区域宽度跳动。
- 鼠标移入或滚动内容时显示，停止操作后自动隐藏。
- 适合 `QScrollArea`、`QTreeWidget` 和 `QTableWidget`，通过 `setVerticalScrollBar()` 接入。

## OverflowMarqueeLabel

`OverflowMarqueeLabel` 是按“单行、两行、滚动”逐级展示短文字的标签。

- 适合表格中的版本号、构建号等列宽有限但需要展示完整内容的字段。
- 单行能放下时居中静止；单行放不下时先拆成两行完整显示；两行仍放不下时才循环向左滚动。
- 进入滚动模式时通过 tooltip 保留完整原文。
- 调用方式与普通标签相近，使用 `setText()` 更新内容，使用 `setTextColor()` 设置可选提示色。
- 控件隐藏时自动停止计时器；不支持富文本、换行和选择复制。

## GroupedLauncherGrid

`GroupedLauncherGrid` 是开始菜单式的一层分组图标网格。

- 适合常用文件、快捷启动器等需要把一个图标拖到另一个图标上建立分组的场景。
- 支持普通项目内部排序、拖到项目上请求合组、拖到分组上请求加入分组，以及从资源管理器拖入本地路径。
- 支持可选的整行分隔符节点，适合命令视口；常用文件页面不传入分隔符即可保持纯分组网格。
- `launcher_tile_metrics()` 允许调用方统一复用图标卡片逻辑，同时按业务传入宽卡片或方形卡片尺寸。
- 控件只发送 Qt signal，不读写配置、不验证路径、不打开文件；调用页面必须处理 `merge_requested`、`move_requested` 和 `external_paths_dropped`。
- 只支持一层分组，不适合多层目录树或递归分组。

## ThemedIconButton

`create_themed_icon_button()` 创建下载、更新和常用设置页面共用的图标按钮。

- 统一使用 `downloadToolButton` 的尺寸、边框、圆角和亮暗主题样式。
- 自动使用当前主题图标，并保存 `iconPath` 供主题切换时重建图标。
- 调用方只需传入父控件、Qt 资源图标路径和 tooltip，再连接 `clicked` 信号。
- 适合工具栏中的设置、清空、打开目录等图标操作；不适合状态列中的暂停、取消按钮。
- 主题切换时，页面须调用 `refresh_tool_button_icons(root, is_light)` 刷新其下所有
  带 `iconPath` 的按钮；只靠构造时的主题猜测不够，切换后图标会停留在旧主题。

## Tooltip Policy

`tooltip_policy` 是应用级统一鼠标提示策略。

- 应用启动时调用 `install_tooltip_policy(QApplication.instance())` 一次；之后每次 QWidget 的 tooltip 显示事件都会走同一显示路径，不复用上一次富文本的文档边距。
- `format_tooltip_text()` 会清除富文本自身的 margin/padding；短文本保持自然宽度，超过 72 个字符或带换行的文本按 360px 自动换行。
- 函数会转义普通文本，避免提示内容被错误解析成 HTML。
- 不负责颜色、边框、内边距等视觉样式；这些由各主题中的同一套 `QToolTip` 规则控制。

## FloatingFeedback

`FloatingFeedback` 是主窗口右下角的短暂操作结果文字。

- 适合“设置已保存”“已取消更改”等已经完成的低频操作反馈。
- `show_feedback(text, kind, scale_manager)` 会以无背景文字显示，并上浮、淡出；`kind` 只允许 `success` 和 `cancel`。
- 必须挂在稳定的主窗口内容容器上，不能挂在会被切换或销毁的设置子页面上。
- 只能在业务真正完成后触发，例如 `QDialog.accepted` 或 `QDialog.rejected`；字段校验失败、普通按钮点击和后台任务开始时不能显示成功反馈。
- 连续调用会覆盖旧动画，只显示最新结果，不会堆积多条消息。
- `show_mode_transition(title, detail, scale_manager)` 用于主机模式等会改变可用功能范围的切换：顶部居中显示 2.4 秒横幅，带轻微下滑淡入和停留后的淡出；不适合普通保存提示。

## SettingsNavPanel

`SettingsNavPanel` 是带分组标题、图标和文字的设置侧边栏导航面板。

- 适合设置窗口、偏好设置页等需要左侧分类导航、右侧内容堆栈的场景。
- 使用 `add_title("设置")` 添加一级标题，使用 `add_section("分组名称")` 添加灰色小标题，再使用 `add_button("名称", "图标资源路径")` 添加导航按钮。
- `buttons` 保存所有分类按钮；调用方可按顺序连接 `clicked` 信号，再使用 `set_checked()` 或 `uncheck_all()` 控制选中状态。
- 亮暗主题切换后，调用方必须调用 `set_light_theme(is_light)`，使图标在亮色主题显示深灰、暗色主题显示浅色。
- 视觉样式由 `settingsCategoryPanel`、`settingsCategorySectionTitle` 和 `settingsCategoryButton` 三个 QSS 选择器控制；调用窗口需要加载设置窗口主题 QSS。

## PathDropFilter

`install_path_drop_support(app)` 是应用级拖拽导入过滤器，让路径输入框支持从浏览器、文件管理器直接拖拽填入路径。

- 应用启动时调用一次 `install_path_drop_support(QApplication.instance())`，返回的过滤器挂在 `app` 属性上防止回收。
- 识别目标：设置过 `winboxPathDrop=True` 属性的 `QLineEdit` 拖入时填入第一个本地路径；`PathListEditor`（不含 `FILES_WITH_TARGET` 模式）拖入时把全部本地路径追加到列表并去重。
- 标记方式：设置页路径框统一走 `setup_path_input()`，弹窗与主窗口业务页路径框在 `dialog_form_helpers.path_row()`、`packet_capture/ui_helpers.create_path_row()` 中自动标记；导出对话框等直接构造的路径框需单独设置 `setProperty("winboxPathDrop", True)`。
- 使用 Qt 动态属性而非 objectName 标记，因此与 `captureLineEdit` 等业务 QSS 名称共存，不会改变输入框外观。
- 通过祖先链识别，拖到 `PathListEditor` 内部 `QTextEdit` 上同样生效。
- 只处理本地文件/文件夹 URL；网络链接或非本地内容不拦截，保持控件原有行为。
- `FILES_WITH_TARGET` 模式需要“源 => 目标”成对内容，拖放没有目标目录，不启用拖拽。
- 不修改任何视觉样式，不为控件增加 QSS 属性。

## PathListEditor

`PathListEditor` 是“多行路径列表编辑器”。

适合场景：

- 需要用户填写多个文件路径。
- 需要用户填写多个文件夹路径。
- 需要用户一行一个维护路径列表。
- 需要通过按钮批量添加多个文件，或添加文件夹。

主要能力：

- 内部包含 `QTextEdit` 多行输入框。
- 右下角带“添加”按钮。
- 支持添加多个文件。
- 支持添加文件夹。
- 追加时自动去重。
- 保持现有文本不丢失。
- “添加”按钮使用 `settingsToolbarButton` 语义样式；调用方需要加载设置窗口 QSS，才能获得统一按钮外观。

常用模式：

- `PathListEditor.FILES_AND_DIRS`：允许添加文件和文件夹。
- `PathListEditor.FILES_ONLY`：只允许添加文件。
- `PathListEditor.DIRS_ONLY`：只允许添加文件夹。

调用约定：

- 用 `setPlainText()` 回显保存过的内容。
- 用 `toPlainText()` 获取用户最终填写内容。
- 保存时仍按一行一条解析，不改变原有配置结构。

限制：

- 文件夹选择受 Qt 原生对话框限制，通常一次只能选择一个文件夹。
- 复制规则这类复杂格式只帮用户添加源路径，不自动猜目标路径。

## CenteredComboBox

`CenteredComboBox` 是文本居中的下拉框。

适合场景：在 `QTableWidget` 等网格布局中使用 `QComboBox` 时，原生 `QComboBox` 文字左对齐，视觉不统一。

调用方式：直接替换 `QComboBox` 即可，无需额外设置。

限制：仅影响绘制时的文字对齐，不影响弹出列表的行为。

## ComboAlignedLabel

`ComboAlignedLabel` 是与 `CenteredComboBox` 文字位置一致的固定标签。

- 适合表格列中“可选项只有一个”的情况：不显示无意义的下拉箭头，但文字仍和相邻可切换下拉框对齐。
- 调用方式：传入文字和父控件后，按普通 `QLabel` 设置 `objectName`、tooltip 和尺寸策略即可。
- 限制：它只处理文字绘制位置；背景、文字颜色仍需由已有 QSS objectName 提供。

## MultiFileSelector

`MultiFileSelector` 是带三态“全选”复选框的多文件选择列表。

- 适合下载脚本一次解析出多个文件、用户需要选择任意子集的场景。
- 调用方式：传入下载条目列表和初始索引集合；通过 `selected_indexes()` 读取选择，并监听 `selectionChanged` 同步调用方状态。
- “全选”在全部未选、部分选中、全部选中时分别显示未选、半选和勾选状态；不保存配置或执行下载。

## RenameRuleEditor

`RenameRuleEditor` 是“更新后重命名规则编辑器”。

适合场景：需要维护多条 `源文件路径 => 新文件名` 规则，并支持通过“添加”按钮选择文件后填写新名称。

调用约定：

- 用 `set_rules()` 回显保存过的规则列表。
- 用 `get_rules()` 获取用户最终填写的规则列表。
- 如果要启用“添加”按钮，调用方必须传入 `text_input_dialog_cls`，例如设置页传入 `TextInputDialog`。

限制：公共控件本身不 import `settings_pages`，避免公共组件反向依赖具体业务页面或弹窗。

## BounceScrollArea

`BounceScrollArea` 是带边缘回弹效果的滚动区域。

适合场景：设置页、较长弹窗、说明面板等需要纵向滚动的页面骨架。

调用约定：按普通 `QScrollArea` 使用，设置页优先通过 `settings_widgets.create_settings_scroll_page()` 创建，避免每个页面重复写滚动区结构。

限制：只适用于滚动区域本身；`QTreeWidget`、`QTableWidget` 这类自带 viewport 的控件不能直接套用，需要单独封装对应控件。

## SweepButton

`SweepButton` 是带扫光/引导态效果的按钮。

适合场景：下载页、更新页顶部操作按钮，以及状态列里需要强调的可点击动作。

调用约定：创建后根据当前主题调用 `set_light_theme(is_light)`；如果只是普通按钮，可调用 `set_hover_sweep(False)` 关闭悬停扫光。

限制：视觉效果依赖项目 QSS 和主题状态；不要在按钮上再叠大量内联 `setStyleSheet()`，否则容易破坏明暗主题一致性。

## LeftResizeHeaderView

`LeftResizeHeaderView` 是支持从指定列左侧分隔线调整宽度的表头控件。

适合场景：

- 目标列位于表格最右侧，但用户需要从该列左边调整宽度。
- 目标列宽度变化时，其他 `Stretch` 列自动重新分配剩余空间。

调用方式：创建表格后将水平表头替换为 `LeftResizeHeaderView(Qt.Horizontal, 状态列号, table)`，并保留目标列的 `Interactive` 模式。

限制：控件只改变指定列的宽度，不改变列顺序；其他列仍使用 Qt 原生表头行为。

## DiscreteTickSlider

`DiscreteTickSlider` 是带离散刻度和拖动吸附行为的水平滑条。

适合场景：界面缩放、字体尺寸、列表密度等只能按固定档位调整的设置项。

调用方式：设置 `setRange()` 和 `setSingleStep()` 后，调用 `set_tick_configuration(全部档位)`；主题切换时调用 `set_light_theme(is_light)`。

限制：当前只支持水平滑条。控件只绘制视觉刻度，当前值应由调用方配合右侧输入框或标签展示，数值保存仍由调用方处理。

## ToggleSwitch

`ToggleSwitch` 是带滑动动画的滑动开关按钮。

适合场景：设置页、弹窗中需要开关切换的选项，如启用/禁用某功能。

调用方式：直接替换 `QCheckBox` 或 `QPushButton` 即可。创建后可调用 `set_light_theme(is_light)` 适配主题；调用 `sync_knob()` 使拨纽立即对齐到当前开关状态（例如程序设置初始值后）。

限制：固定尺寸 40×22，不支持自定义大小。

### HoverRevealSlider

默认隐藏轨道和滑块，鼠标悬停或键盘聚焦时显示，适合设置页中不希望持续抢视觉注意力的数值滑条。
`DiscreteTickSlider` 已继承此组件，新增滑条也应优先继承它；控件仍保留原尺寸和操作区域。

## TaskProgressDialog

源码：modules/common_widgets/task_progress_dialog.py。后台任务共用的无边框进度弹窗，复用主题配色和 6px 细进度条，随缩放调整。

- TaskProgressDialog(title, detail='', parent=None, show_immediately=True, cancel_text='取消任务', progress_formatter=None)；后三项是关键字参数。默认立即显示；可延迟到收到超过一秒的进度更新时显示，无计时轮询。
- 主线程调用 update_progress({'completed': 已完成数, 'total': 总数})；默认显示百分比，可传入 progress_formatter(completed, total) 格式化文字。计量单位由调用方决定。
- 连接 cancelRequested 到所属任务的取消入口；关闭运行中的弹窗也只请求取消。等待后台真正收尾后调用 finish(success, message='')，不强杀线程。
- 成功或取消收尾后回收弹窗；失败显示原因及关闭按钮。组件不访问服务、文件或路由器，不创建后台线程。
- 公共样式键 taskDialogProgressBar 在 light_page_base.qss / dark_page_base.qss；文件传输只保留大小阈值及 MB 文字适配。
- 组件自行通过 `dialog_theme.task_progress_stylesheet()` 加载同源细条样式，无需依赖父页面样式；主窗口和依赖页入口必须一致。

- TaskProgressDialog.update_stage(message) 用于未知总进度的后台阶段，显示忙碌细条而非虚构百分比；收到有总数的 update_progress 后切回确定进度。

## RoundedProgressBar

使用 `rounded_progress_bar.RoundedProgressBar` 替代细条 `QProgressBar`，接口相同。保留 Qt 主题、数值和忙碌动画，通过半圆边界裁切修正满进度及动画两端出现直角；不创建额外定时器。公共任务弹窗及隐私进度条已复用。

## Widget Event Filters

`widget_event_filters.install_widget_event_filter(app, filter, accepts)` 通过原生 QWidget polish 注册现有与后建控件的过滤器，保留平台样式和 QSS。不使用应用级 Python 过滤器，避免 WebEngine 内部对象包装崩溃；弱引用不延长页面生命周期，无定时器或控件缓存。

### 文字与按钮动画性能

`OverflowMarqueeLabel` 使用控件字体绘制，换行测量仅在内容、宽度或字体变化时更新。`SweepButton` 在隐藏时暂停扫光与呼吸动画，重新显示后恢复；业务页不需要另加计时器。

## CollapsibleSection

`collapsible_section.CollapsibleSection(title, description="", expanded=True, parent=None)` 是简约折叠分组，以细线箭头和文字展示标题（默认 12pt 半粗体，跟随全局缩放），无常驻色块和外框，悬停、按下和键盘焦点状态也不绘制边框。以后新增同类折叠区域统一复用此组件。

- 通过 `addWidget()` / `addLayout()` 添加内容；`set_expanded(value, animate=False)` 可立即回显状态。整行可点击，标题按钮保留键盘焦点和空格操作。
- 样式统一放在 `themes/settings_partials/settings_light.qss` / `settings_dark.qss` 的 `settingsCollapse*` 规则，通过 `build_base_stylesheet()` 加载；仅需折叠条的主页面使用 `dialog_theme.collapsible_section_stylesheet(light_theme)` 提取同源规则；不在页面上叠加内联样式。
- 箭头使用调色板矢量绘制，跟随主题与公共缩放；每组仅持有一个随父对象回收的展开动画，首次显示默认不播动画，不读写配置。
- 旧 `settings_pages.settings_widgets.CollapsibleSection` 保留导入兼容；新调用方直接从公共模块导入。


### 公共表头样式

表头统一从 `dialog_theme.table_header_stylesheet(light_theme)` 加载 `themes/table_header_light.qss` / `table_header_dark.qss`：使用轻微对比的蓝灰底色、清晰文字、细底线与列间分隔线，使表头分列明确，不画凸起色块。主页面基础样式与弹窗基础样式均已接入；新表格复用公共行代理、行高、滚动条和 `ResizableListPanel`，不要在业务页面复制表头配色。
