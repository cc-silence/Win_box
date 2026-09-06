# 历史规则归档（不自动加载）

## Project
WinBox — PySide6 GUI Windows toolbox. Entry point: `python main.py` in `WinBox_python/`.

## Architecture (核心文件)

- `main.py` — 应用入口，`MainWindow` 类，主题切换编排
- `modules/ui_main.py` — **生成文件**（Qt Designer）；`modules/resources_rc.py` — **编译资源**（无 `.qrc` 源文件）；均勿手改
- `modules/app_settings.py` — 运行时常量（`MENU_WIDTH` 等）
- `modules/app_functions.py` — `setThemeHack()`：各主题选中菜单色
- `modules/ui_functions.py` — 最大化/还原、菜单折叠动画、侧边面板
- `modules/interaction_guards.py` — 关键操作双击防抖
- `modules/network_policy.py` — 网络通道：WinBox 代理 / 系统代理 / 直连
- `modules/ui_scale_manager.py` — DPI 缩放
- `modules/update_settings_manager.py` — 更新全局选项持久化
- `modules/frameless_dialog.py` — 无边框弹窗基类
- `modules/config_manager.py` — 多文件配置，可移植路径 `{APP_DIR}` / `{USER_DOWNLOADS}`
- `modules/icon_utils.py` — 图标运行时反色（QPainter SourceIn）
- `modules/platform_services/local_gpo_firewall.py` — LocalGPO 防火墙（Python IGroupPolicyObject 写 Registry.pol），见"Windows 防火墙规则"
- `modules/platform_services/startup_firewall.py` — 启动联网组件防火墙审计

业务子目录：`config_services/`、`download_services/`、`update_services/`、`version_services/`、`platform_services/`、`common_widgets/`、`settings_pages/`、`main_pages/`。目录结构见文末。

## 主题系统

三种状态：`"默认主题"`（ui_main.py 内嵌 QSS，深色）、`dark.qss`、`light.qss`。

切换链：`toggleMainTheme()` → `applyThemeName()` → `applyThemeFile()` → `refreshSidebarIcons()`。

## 侧边栏菜单折叠（脆弱，勿破坏）

- 侧边栏按钮图标必须用 QSS `background-image: url(...)`，**禁止 `setIcon()`**。折叠靠 overflow 裁剪：`border-left:22px transparent` + `padding-left:44px` = 66px，侧边栏宽 60px。
- 亮色主题：`generate_dark_icon_file()` 生成暗色图标文件，用绝对文件 URL 引用；深色主题用 Qt 资源路径（`:/icons/...`）。
- 标题栏按钮（`settingsTopBtn`、`minimizeAppBtn` 等）用 `setIcon()`，无折叠问题。

## 图标反色

- `get_theme_icon(resource_path, is_light)` — 运行时内存反色 `QIcon`（SourceIn → #555555），用于 `setIcon()`。
- `generate_dark_icon_file(resource_path, output_dir)` — 保存反色 PNG 到磁盘（已存在则跳过），用于 QSS `background-image`。

## Commands

```powershell
# Run
python main.py

# Syntax check
python -m py_compile .\main.py

# Build (PyInstaller)
python scripts/build_release.py
```

无测试框架。无 `.qrc` 源文件。

## BAT 文件编码与行尾（容易出错）

- 中文 BAT 必须 **GBK + CRLF**，且 `@echo off` 与 `chcp 936 >nul` 必须放最前面（切换代码页前不能有中文内容）。
- 写：`wb` 模式写 `encode('gbk')` 的 bytes；读：`rb` 读后 `decode('gbk')`。**禁止** text mode + `newline='\r\n'`（会把已有 CRLF 变成 `\r\r\n`）。
- 修改步骤：`rb` 读 → decode('gbk') → 按 `\r\n` 改 → join → encode('gbk') → `wb` 写，全程手动控制 CRLF。
- 写完后验证三项：无 `\r\r\n`、decode('gbk') 无乱码、无 `�` 和 `?`。
- 改 GBK BAT 优先用 GBK 安全的精确字符串替换；用 `apply_patch` 前必须先转 UTF-8、改完再转回 GBK。
- Python 拼 BAT 内容时用 `'\r\n'` 作行尾分隔符。
- 测试：至少 `cmd /c 文件.bat` 跑一次确认无编码错误。

## 更新脚本工作目录与外部依赖

- `user_scripts/update/` 是随包只读资源目录；用 `%~dp0` / `$PSScriptRoot` / `__file__` 定位资源，**禁止**在其中写下载包、解压文件、临时文件或删除文件。
- 自定义更新/后置脚本统一 5 参数：下载包 `%1`、安装目录 `%2`、目标目录 `%3`、软件名称 `%4`、本次可写工作目录 `%5`（Python 对应 `sys.argv[1..5]`）。
- 临时文件一律放 `%5`（`%LOCALAPPDATA%\WinBox\update-work\`）；成功清理，失败保留现场。
- 脚本必须返回真实退出码；后置脚本必须同步等待，非 0 退出码 / 超时 / 缺失 / 提权失败都必须使本次更新失败。
- `require_admin` 的主脚本和后置脚本走同一 UAC 启动路径，显式使用工作目录；BAT 用 `cmd /d /s /c call` + 正确引用（路径含空格仍能运行）。
- 依赖 7-Zip / tar / certutil / PowerShell / 安装器等外部工具时，执行前必须检查存在且可执行；错误提示说明缺什么工具、当前脚本、安装建议；优先随包工具、标准安装路径、`PATH`。
- 配置中的脚本、图标等随包路径必须用 `{APP_DIR}`，禁止保存开发机绝对路径（如 `C:\Users\...`）。

## 开发规则（要点）

### 协作进度用语
- 向用户发送 commentary 实时进度信息时，使用以下中性代号：抓包 → `zb`、Wi-Fi 扫描 → `S`、PMKID 功能 → `P`、握手功能 → `H`、WPS/Pin 功能 → `W`、在线密码验证 → `V`、monitor 接口 → `M 接口`、路由器目标地址 → `目标 ID`、远端工具名称 → `A 工具`/`H 工具`、原始结果文件 → `R 文件`、主动无线操作 → `D 操作`、SSH/SFTP → `远程连接`/`文件传输`。
- commentary 实时进度中不展示具体命令、命令参数、目标地址、工具调用细节或无线目标标识；只说明对应模块的开发、验证、停止、同步和清理状态。
- 示例（正确）：正在验证 P 模块的任务启动、停止、结果同步和临时资源清理。
- 示例（禁止）：正在执行带过滤参数和 BSSID 目标的 H 工具采集命令。
- 源码、界面文字、配置、日志、技术文档和最终结果说明仍使用准确术语，避免影响产品可读性和代码可维护性。

### 工作范围
- `Win工具箱` 目录可直接维护（尤其是其中的脚本，须遵守其编码/行尾/验证规则）；代码实现按功能归属选择 `WinBox_python` 或 `Win工具箱`。
- 说明文档只有在用户明确指定时才修改（如 AGENTS.md、`修改说明/修改说明`）。
- 需求无法按当前条件实现时，先说明原因并讨论替代方案，不反复瞎试。

### 解决问题方式
- 从根源解决，避免临时补丁（尤其 timer 类）；不走"先堆代码"路线，新功能一开始就按可维护结构拆分。
- 修改已有功能优先找公共结构 / 公共函数 / 公共样式，避免逐个控件打补丁；批量处理先做一个确认再推广。
- 新功能必须考虑异常：资源缺失、路径失效、配置损坏、用户误删、导入不完整等；外部资源保存前和使用前都要校验存在性、类型、权限。
- 资源缺失不能崩溃：用占位图标、禁用按钮或明确提示，并说明用户需补哪个文件。
- 错误提示至少包含：出错资源、原因、建议处理方式，不能只显示"失败"。
- 导入/分享/迁移配置时区分"配置数据"与"依赖资源"；资源检查只作辅助排查，真正入口仍须自己做必要校验。

### 跨平台预留
- 为未来 Linux 预留：Windows 专用命令/路径/扩展名/权限/进程管理集中封装到 `platform_services`，不散落业务代码；接口命名不阻碍扩展；当前只实现 Windows 行为，不新增无需求的 Linux 实现，不过度设计。

### 固定口令
- "总结规则" → 总结本次操作中用户提出的规则类建议并更新本规则文档（替换/删除冲突重复的旧规则），后续按最新规则执行。
- "执行规则" → 先读本规则文档，再按最新规则执行。
- "执行修改方案" → 读 `修改说明/修改说明/修改方案.md`；清楚且无明显问题直接执行，有不理解/冲突/高风险先询问。

### 编码和中文
- Python 代码、注释、界面文字一律 UTF-8；BAT 脚本按上文 GBK 规则。
- Windows 下 PowerShell 命令里不写中文；批量写中文用明确 UTF-8 方式；PowerShell 显示乱码不代表文件损坏，须用 Python 按 UTF-8 读取验证。
- 改 Python 文件后必须 `py_compile`；修改后扫描 `�` 和 `??`。
- Qt 生成文件只在必要时修改，且不改类名、控件名、QSS 选择器。

### 中文注释（可维护性）
- 新增代码必须有清晰中文注释，面向只有 Python 基础的人。
- 每个新类和主要函数说明：作用、输入参数、返回值、是否修改文件/界面/配置、调用限制或副作用。
- 关键逻辑写简短中文注释（为什么这样判断、为什么延迟到确定按钮保存、为什么用 `{APP_DIR}`）。
- 不写"设置变量""调用函数"这类逐行翻译的无意义注释；公共函数写清调用约定；有副作用必须注明。
- 修改任何 `.py` 时，发现已有注释不清晰要同步补充；注释不足视为未完成。

### 主题和样式
- 颜色/边框/背景/按钮样式写进 QSS，不在功能代码里手写；Python 只管结构、状态、业务逻辑。
- 新窗口、新页面必须同时考虑深色和亮色主题；新增 QSS 两版都要提供。
- QSS 用图标必须检查亮色可见性（`images/icons/` 部分 PNG 是白色，亮色背景不可见）：
  - `setIcon()` → `get_theme_icon()`；QSS `background-image` → 亮色用 `generate_dark_icon_file()`，深色用 Qt 资源路径。
- 用户不易理解的设置项必须加 tooltip：做什么、开关影响、优缺点、推荐默认值、不懂是否保持默认；高风险选项明确提示风险（删除目录、覆盖、管理员权限、注册表、服务、重启、执行脚本）。
- 界面要有清晰视觉层级：页面标题 > 分组标题 > 说明 > 表单标签 > 输入控件；分组标题突出"这块是什么"，说明弱化；标签列不过宽，标签到输入框间距约 8-10px；备注等辅助字段固定高度。
- 折叠分组标题只写分组名，说明放展开区且权重弱于标题。
- 界面不出现"第一版只保存配置""后续再实现"等开发文案。
- 用户可见说明（文档/提示/tooltip）写给普通用户：这是什么、必须遵守什么、推荐怎么做；推荐项拆成短列表一行一个；区分"强制规则"与"推荐做法"。

### 窗口和模块拆分（公共组件优先）
- **新增任何控件/页面/弹窗前**，先查：`common_widgets/` → `folder_dialogs.py` → `settings_widgets.py` → `dialog_form_helpers.py` → `main_pages/` grep 相似交互模式；有现成直接复用或继承。
- 弹窗必须继承 `FramelessDialog`；**禁止** `QInputDialog` / `QMessageBox` 系统弹窗（不随主题切换样式）。
- 两处以上出现的结构/交互/提示/表单/路径输入/列表编辑，优先抽公共组件或 helper；跨功能组件放 `common_widgets/`。
- 新增公共组件同步更新 `common_widgets/README.md`（解决什么问题、适用场景、调用方式、限制）。
- 新功能按业务域放对应目录（`settings_pages/`、`download_services/` 等），不堆进大文件。

### 工程结构与技术债
- 文件 >800 行评估拆分，>1200 行除紧急 bug 外不追加职责；一个文件承担 UI/配置/进程网络/业务/平台三类以上职责必须拆分。
- 目录按业务边界组织，不按技术类型粗略归类；生成文件与手写业务文件明确区分。
- 依赖方向：页面层 → 服务层 → 平台层/工具层；服务层和平台层**禁止反向 import** 页面或设置页。
- 服务层需要用户确认/弹窗时，把确认提前到页面层完成，结果作为普通参数传入，不在服务层建 QDialog。
- 结构问题不能只口头承认：立即小步重构、记录后续重构任务、或说明为何当前不能重构及风险。
- 重构小步走：先拆一个文件 → 编译验证 → 运行关键流程 → 再下一个，避免大范围 import 崩坏；拆分保持外部行为不变（改名先搜调用方）。
- 每轮整理后扫描乱码、检查反向依赖/死 import/重复职责，并复盘是否只是换地方堆代码。

### 命名
- 名字必须表达内容；目录：`*_pages`、`*_window`、`*_widgets`、`*_style`/`*_theme`、`*_services`/`*_manager`；代码目录与数据目录分开；名字有两种理解就换更明确的。

### 配置和路径
- 配置按功能拆分文件；用户运行中变化的配置放 `config`；路径必须可移植：项目内 `{APP_DIR}`、用户下载 `{USER_DOWNLOADS}`。
- 界面可显示真实路径，但保存配置时尽量转回可移植路径；随包工具放项目内（如 `bin/aria2/aria2c.exe`）。

### 软件配置列表
- 树状结构，支持完整拖拽（文件夹和下载项排序、下载项跨文件夹移动）。
- 右键文件夹：新建文件夹 / 新建下载项 / 重命名 / 删除（整组删除需确认，含所有子项）；右键下载项：编辑 / 删除。
- 新建/编辑必须弹独立编辑窗口；字段：软件名称、图标、获取下载链接脚本、默认下载方式、启用状态、备注。
- 脚本支持 `.py` / `.bat`（其他禁止保存），保存 `script_type` 字段，运行优先读该字段；脚本统一放 `user_scripts/download_link`，Python 与 BAT 分目录。
- 更新方案在编辑窗口里只保存配置，不执行安装/覆盖/备份/恢复/重启；默认"只下载，不自动安装"；更新前保留配置由用户自己指定文件或目录。
- 更新脚本与获取下载链接脚本用途不同，分字段分目录保存。树保存到 `config/software_items.json`；主窗口不显示空文件夹或全禁用文件夹。

### 后台任务和并发
- PySide6 主线程只负责界面与用户交互，不执行耗时任务；后台任务经 Qt signal 或线程安全机制更新 UI。
- 下载、检测、脚本运行、抓包、外部工具等耗时功能放后台；软件下载优先 aria2；外部程序优先 `QProcess`/独立进程。
- 所有后台任务要有超时、错误捕获、日志记录、可取消设计。

### 日志和失败排查
- 新增/修改下载、检测、更新功能时同步考虑失败日志；成功流程显示在界面，日志不记录成功流水账。
- 日志重点记失败/异常/排查信息；失败日志至少定位：哪个软件、哪个脚本/文件、什么动作、什么下载模式、失败原因、建议处理。
- 界面提示让普通用户看懂；详细异常/堆栈/错误码写日志。

### 验证
- 修改后至少运行相关 `.py` 的 `py_compile`；扫描 `�` 和 `??`。
- 新增设置页检查保存/取消/重新打开回显/主题切换/缩放；拖拽、右键菜单、删除确认、路径复制做离屏或最小交互验证。
- 验证命令若因 PowerShell 本身问题失败，说明原因并用更小的命令重试。

### 界面选项与执行逻辑一致性
- 界面上任何可勾选/填写/选择的功能项必须在对应执行路径真实生效，不能只保存配置执行器不读。
- 新增/修改设置项同时检查三处：界面显示/隐藏、配置保存/标准化、实际执行逻辑；策略不支持的功能界面隐藏或禁用。
- 更新策略新增公共开关时列出支持矩阵；修改更新执行器后反向审计设置窗口按钮。
- 删除/覆盖/替换前必须完成校验（文件存在、签名验证、压缩包可解压）；备份/恢复必须成对考虑。
- "界面有功能但执行不生效"按严重问题处理：先停止叠加新功能，审计同类选项，再修根因。

### 任务管理和中断恢复
- 用户说"停"时判断意图：紧接新要求 → 是批量提需求，已确认计划不能丢弃，做完新需求回头继续；指出方向错误 → 停下重新讨论。
- 被中断的计划显式重新入队；用 todowrite 时被中断条目保留 pending / in_progress，不能标 completed；多个需求全部记录再开始。
- 每完成一个可独立验收的大项，必须立即更新本文对应的“当前尚未实现功能清单”和“当前仅完成的架构能力”；只有代码、界面/配置（如涉及）和验证全部完成后才能标记已完成，禁止积攒多个阶段后凭记忆补写。

### 批量修改策略
- 大量同类修改不能一次全改完；先改 1-3 个确认方案成立（编译、功能、样式），再批量推广；需用户配合测试的尤其如此。

### 修改节奏和质量
- 不追求速度追求质量；改前通读相关完整上下文（至少函数级别）；每次只改一个方面，改完验证再继续。
- 组件方案变更先在头脑走完整逻辑路径（初始化、交互、主题切换、缩放）。
- 同一问题修改多次仍未解决 → 停下来分析根因或换角度，不继续同一条路调参数；新样式/组件优先复用已有。

## 新增软件规则

### 参考顺序
- 先在旧 `Win工具箱\Script\下载\` 和 `Script\更新\` 找原脚本，分析获取链接、版本检测、更新流程；再参考已添加的同类脚本（`download_link/python/下载_Xray-core.py`、`download_link/bat/下载xray.bat`、`update/Xray内核_更新.bat`），保持 JSON 输出格式、参数处理、代码风格一致。

### 下载脚本
- 每个软件同时创建 `.py` 和 `.bat` 两个脚本，分别放 `user_scripts/download_link/python/` 与 `bat/`；默认优先 Python。
- 区分 32/64 位时支持 `--arch`（Python）和 `%1`（BAT）。

### 版本检测
- 按旧脚本的本地版本获取方式（如 `naive.exe -version`、`xray.exe version` 输出格式）设置 `software_items.json` 的 `version_check`，不关心用户实际安装路径。

### 软件图标
- `images/user_icons/icons_software/` 缺图标时搜索合适的官方 png；代理类软件找不到官方图标统一用 `proxy_generic.png`。

### 更新方案（最重要）
- 修改/创建更新方案前完整读旧更新脚本：解压到哪、保留什么配置、杀什么进程、用什么工具、是否删除下载包。
- 内置策略够用优先内置：`download_only` / `run_installer` / `extract_copy`（合并旧 extract_copy_dir/multi_dirs）/ `multi_target_copy` / `custom_script`，不在 `software_items.json` 之外创建额外脚本。
- 不足时用 `custom_script`，直接在旧 BAT 上改（参考 `Xray内核_更新.bat`），不要重写新脚本。
- 必须向用户说明：原脚本操作流程、所选方案及理由、各配置项值；不能遗漏配置保留、进程处理、目标路径。

### GitHub Release 下载脚本禁止使用 API（重要，反复出错过）
`api.github.com/repos/.../releases/latest` 未认证请求频率限制严格（同 IP 短时多次返回 403），下载和版本检测脚本都会被影响。

- **Python 脚本**：`urllib.request.Request` 加 `method="HEAD"` → `response.geturl()` 取最终 URL → 正则 `/releases/tag/([^/]+?)` 取 tag（参考 `下载_Xray-core.py`）；用 `ALLOW_INSECURE_SSL_FALLBACK` 应对 Windows 证书链不完整。
- **BAT 脚本**：`curl -k -sL -o nul -w "%{url_effective}"` 取最终 URL，再 PowerShell regex 取 tag（参考 `下载v2rayN.bat` / `下载GOST.bat`）；**不要** `api.github.com`、不要 `curl + temp json + ConvertFrom-Json`；CRLF 行尾、UTF-8 无 BOM。
- 文件名/URL 构造：tag 通常是 `v版本号`（如 `v3.2.6`），压缩包文件名可能带或不带 `v`，按实际发布规律构造；拿到 tag 后直接拼 `github.com/{owner}/{repo}/releases/download/{tag}/{filename}`，无需模拟 browser_download_url。
- **检查清单**：1. 无 `api.github.com`；2. Python 是 HEAD 跳转 / BAT 是 `url_effective`；3. 正则匹配实际 URL 格式；4. 文件名与 Asset 名称完全一致；5. BAT 为 CRLF + UTF-8 无 BOM；6. Python 过 `py_compile`。

## Windows 防火墙规则（LocalGPO，容易出错）

持久放行规则统一通过 Python 平台模块 `modules/platform_services/local_gpo_firewall.py` 写入本地组策略源 `Registry.pol`，使规则在 gpedit.msc 中可见，再用 `gpupdate /target:computer /force` 应用并验证 ActiveStore。**发布包不依赖任何外置 PowerShell helper**（`build_release.py` 禁止再带 `bin/WinBoxGPO防火墙.ps1`）。

### 核心机制（`local_gpo_firewall.py`）

- 通过 ctypes 调 `IGroupPolicyObject` COM：`OpenLocalMachineGPO` → `GetRegistryKey` → 在 `Software\Policies\Microsoft\WindowsFirewall\FirewallRules` 策略视图删除旧值、写入新 GUID 值 → `Save()` 落入 Registry.pol。
- 规则正文：`v2.30|Action=Allow|Active=TRUE|Dir=Out|App=<程序>|Name=<显示名>|Desc=Managed by WinBox; owner=<owner>|`。`owner` 是所有权隔离标记，启动审计用 `startup`，更新软件用 `update:{software_id}`。
- 修改受全局互斥 `Global\WinBoxLocalGpoFirewall` 串行化，防止并发更新互相覆盖。
- 写完后 `gpupdate.exe /target:computer /force`，再用管理员 PowerShell 查 `Get-NetFirewallRule -PolicyStore ActiveStore` 验证（最多重试 5 次）。只有注册表字符串不能证明规则生效。
- 迁移清理：删除旧版直接写 `Policies` 运行键的同路径规则（`WinBox Allow - ` 前缀）和旧 `WinBox Temporary Network Access` 分组本地规则，避免新旧规则同时存在。

### 提权与调用约定

- 普通进程先 `check_rules()` 非提权读 Registry.pol（正则 `v2\.30\|[^\x00\]]+\|`）比对是否已完全一致，一致则跳过 UAC。
- 否则 `run_elevated_request(request)` 用 UAC 启动隐藏入口：源码环境跑 `python main.py --local-gpo-firewall <request.json> <result.json>`，打包后跑 WinBox.exe 同参数（`main.py` 里 `LOCAL_GPO_FIREWALL_ARG` 分支只做该操作，不加载 Qt）。结果写 JSON，普通进程据此判定。
- 任何要新增持久规则的功能，只调用 `windows_firewall.ensure_persistent_allow_rules(paths, owner=..., display_names=...)` / `remove_persistent_allow_rules(...)`，不要在业务代码里手写 COM 或注册表。
- **禁止** `reg add/reg delete` 直接维护 `HKLM\SOFTWARE\Policies\...\FirewallRules` 运行键、`netsh advfirewall` 或 `New-NetFirewallRule` 创建持久规则——gpedit 看不到且刷新策略会覆盖或残留。仅"会话内临时放行"（版本检测 BAT 的 PowerShell 联网）仍走提权 PowerShell `ensure_temporary_allow_rules`。

### 两类持久规则

1. **启动审计**（`startup_firewall.py` + `desktop_shell/startup_firewall_controller.py`）：主窗口首帧后 `ResidentRuntime` 在后台线程调用；仅当默认出站为阻止时才创建；放行主程序、`WinBoxScriptHost.exe`、`bin/aria2/aria2c.exe`、`bin/curl/curl.exe`。owner=`startup`，规则名 `WinBox Startup - <hash>`。失败经 `engineError` 信号给下载页反馈，不弹窗。
2. **更新后添加**（`update_services/firewall_rules.py`，策略 POST 步骤）：owner=`update:{software_id}`（缺少稳定 ID 直接失败），显示名用 EXE 完整路径；规则创建失败使本次更新判失败，但**不回滚已更新的程序文件**。

### 修改防火墙代码检查清单

1. 加规则前先 `grep ensure_persistent_allow_rules` 找所有调用方，确认 owner 唯一、路径是解析后的绝对路径、EXE 已存在。
2. 服务层只返回结构化结果，UAC/确认弹窗必须在主线程提前完成，worker/后台线程内不得建对话框。
3. 改 LocalGPO 逻辑后至少验证：Registry.pol 含目标规则、`gpupdate` 成功、ActiveStore 真实生效、UAC 取消与超时路径、迁移时旧规则被清干净。

## 更新管线执行顺序（容易出错）

## OpenWrt 抓包迁移项目（2026-09）

### 总目标

将 `C:\Users\CC\Desktop\Work\Win_box\MintToolBox` 中的 **OpenWrt 路由器抓包功能**迁移到：

`C:\Users\CC\Desktop\Work\Win_box\WinBox_python`

本次只迁移 OpenWrt 路由器功能，Mint/Linux 本机抓包暂不处理。最终 Windows WinBox 作为
控制端，通过 SSH/SFTP 控制已授权的 OpenWrt 设备完成扫描和抓包；Linux 本机的 APT、UFW、
NFS、systemctl、sudo、`iwconfig` 等不能直接复制到 Windows。

### 页面结构约定

WinBox 左侧主菜单必须有独立的“抓包”按钮，页面使用主窗口 `QStackedWidget` 动态加入，
不得修改生成文件 `modules/ui_main.py`。

外层抓包页面保留两个平台标签：

```text
抓包
├─ Windows 本机抓包（当前只做能力检测，后续另行实现）
└─ OpenWrt 远程抓包
   ├─ 常规抓包
   └─ 抓包设置
```

OpenWrt 内部必须是两个顶层标签，不拆成五个标签：

- `常规抓包`：共享 Wi-Fi/AP 表和右侧工具栏，集中放模式、频段、扫描、PMKID、常规握手、
  秒 Pin、猜密码等功能入口。
- `抓包设置`：SSH、设备信息、依赖安装、抓包参数、猜密码字典和相关设置。

高级 Pin 继续使用独立 `FramelessDialog`，不新增顶层标签。界面先按 MintToolBox 当前源码
的布局复刻，颜色、按钮、输入框、表格和弹窗样式使用 WinBox 现有主题体系。

### MintToolBox 功能基线

OpenWrt 功能范围以 `MintToolBox/AGENTS.md` 为准，主要包括：

- SSH 登录/登出和路由器版本、架构、无线 radio、频段、内存、存储、SFTP 能力探测。
- Wi-Fi 扫描：BSSID、SSID、信号、客户端、WPS、信道和加密方式。
- `全局自动`、`手动过滤`两种模式以及 2.4G/5G 选择。
- PMKID 全局抓包和按 BSSID 过滤抓包。
- 常规定向 WPA/WPA2 四次握手抓取。
- 秒 Pin、普通 Pin、离线 Pin、组合 Pin 和 `.wpc` 进度恢复。
- OpenWrt 依赖检测、确认后在线 `opkg` 安装。
- 原项目的在线密码字典验证功能作为独立高风险模块，不得混入普通抓包任务。
- 原始 PCAPNG/CAP 结果保留；结果转换以现代 Hashcat `22000` 为目标，转换失败不得删除原始包。

### 当前架构方向

依赖方向固定为：

```text
主窗口/页面层
    ↓
CaptureService / OpenWrt 业务层
    ↓
OpenWrt 子服务
    ↓
平台工具、Paramiko、文件系统
```

页面层只负责控件、用户输入、确认弹窗和状态展示；服务层只负责任务编排和结构化结果；
平台/传输层负责 SSH、SFTP、远程命令和本地文件。服务层和平台层禁止反向 import 页面。

### 目标目录结构

```text
WinBox_python/modules/capture_services/
├─ capture_service.py             # 常驻服务、状态回放、页面唯一业务入口
├─ task_controller.py             # 单任务互斥、取消、状态机
├─ task_worker.py                 # QThread worker，禁止创建 QWidget/QDialog
├─ capture_logging.py             # 失败日志，不记录密码和数据包正文
├─ backends/
│  ├─ base.py
│  ├─ openwrt_backend.py          # OpenWrt 子服务总协调器
│  └─ windows_wifi_backend.py
└─ openwrt/
   ├─ models.py                   # AP、设备、依赖、进度、产物、快照
   ├─ ssh_client.py               # SSH/SFTP、超时、指纹和连接生命周期
   ├─ command_runner.py           # 短命令统一执行、超时、取消、退出码
   ├─ command_builder.py          # POSIX 参数引用和 BSSID/信道校验
   ├─ device_probe.py             # OpenWrt 设备和无线能力探测
   ├─ dependency_manager.py      # 依赖检测和确认后的 opkg 安装
   ├─ remote_process.py           # 本任务远端 PID 所有权和停止
   ├─ radio_session.py            # monitor 会话事务、备份和恢复
   ├─ workspace.py                # 唯一远端目录、本地目录、SFTP 原子同步
   ├─ wifi_scanner.py             # 扫描 AP/客户端并更新模型
   ├─ pmkid_capture.py            # PMKID 全局/过滤任务
   ├─ handshake_capture.py        # 定向握手任务，主动断连默认关闭
   ├─ wps_capture.py              # Pin/WPS/进度恢复
   ├─ password_verification.py    # 独立高风险在线字典验证
   ├─ result_converter.py         # PCAPNG/CAP 验证和 22000 转换
   └─ session_journal.py          # 异常退出后的远端现场记录和恢复

WinBox_python/modules/main_pages/packet_capture/openwrt/
├─ openwrt_page.py                # 仅两个内部标签的容器
├─ access_point_table.py          # 共享 AP 表和目标选择
├─ capture_tool_panel.py          # 常规页右侧工具栏
├─ capture_settings_page.py       # 设置页滚动表单
├─ connection_section.py           # SSH 设置
├─ device_status_panel.py          # 设备信息
├─ dependency_section.py           # 依赖开关和状态
├─ task_progress.py                # 任务进度
├─ wps_dialog.py                   # 高级 Pin 弹窗
└─ confirmation_helpers.py        # 主线程风险确认
```

### 常驻服务和页面生命周期

- `ResidentRuntime` 持有 `CaptureService`，页面只订阅服务快照。
- OpenWrt 抓包、扫描、安装或恢复任务运行时，必须通过 `activityChanged` 阻止主窗口释放。
- 页面空闲释放不能停止远端任务；页面重建后必须重新回放设备、AP、任务和结果状态。
- 应用退出必须按“停止远端进程 → 清理 monitor/临时配置 → 同步结果 → 关闭 SSH”的顺序处理。
- 任何任务都必须有超时、取消、异常捕获和最终清理；禁止在主线程同步等待远程任务。

### Windows 端平台差异

- Windows 控制端使用 Paramiko SSH/SFTP；不使用 Linux `sudo`、APT、UFW、NFS 服务或 `systemctl`。
- 文件路径分为 Windows 本地路径和 OpenWrt POSIX 远端路径，禁止混用 `os.path.join()` 拼远端路径。
- OpenWrt 远端命令必须按 POSIX shell 规则安全引用；SSID、路径、BSSID、密码和用户参数不能裸拼接。
- NFS 不作为 Windows 默认传输方式；优先使用 SFTP。若未来增加 Windows NFS，必须单独平台适配，
  不能照搬 MintToolBox 的“禁用防火墙/无条件启用防火墙”流程。
- 当前 WinBox 没有 Windows 版 `hcxpcapngtool`、tshark、Reaver、hcxdumptool 或 Hashcat。
  Linux 二进制不能复制到 `bin` 后假定可运行。
- `hcxpcapngtool` 官方工具链以 Linux/OpenWrt 为主要支持平台；转换应设计为可替换后端，
  可在实际设备具备工具时远端转换，或在确认合法、可执行的 Windows 工具存在后使用本地转换。
- Paramiko、cryptography、bcrypt、PyNaCl 等运行依赖必须显式加入 `requirements-build.txt` 和
  PyInstaller 收集配置，不能只依赖开发机已安装环境。

### 不得照搬的 MintToolBox 缺陷

- 不删除 `wireless.default_radio*`，不删除不属于本任务的 monitor 接口。
- 不使用 `killall hcxdumptool`、`killall reaver`；只能按本任务登记的远端 PID 停止。
- 不使用固定 `.bak` 覆盖用户备份；备份必须唯一、成功后才能进行破坏性配置修改。
- 不修改后永久保留 HTTP 软件源，不绕过 HTTPS 校验。
- 不在 Windows 侧关闭防火墙来“解决”同步问题。
- 不使用 Paramiko `AutoAddPolicy` 无条件接受未知主机；首次指纹必须由主线程确认；已保存指纹变化时先阻止连接，再弹新旧指纹对比，用户确认后可替换重连（同地址换设备/重装不断死锁）。
- 不把工作线程中的异常吞掉后当作正常结束；错误必须结构化返回并显示建议。
- 不在主线程执行 `pool.wait()`、`sleep()`、SSH 清理或远端命令。
- 不使用 `QThread.terminate()`作为普通停止方式。
- 不让工作线程创建弹窗；所有确认、覆盖、主动断连、路由器配置修改确认均提前在主线程完成。
- 不把 SSID 直接作为 Windows 文件名；必须处理非法字符、保留名、空 SSID、重名和长度限制。
- 不把旧 HCCAPX 当主格式；原始 PCAPNG 必须可保留，22000 转换失败也要保留原始证据。
- “自动打开目录”、刷新间隔、超时、功能开关等 UI 选项必须在配置、界面和执行器三处一致生效。

### 实施顺序

每完成一个阶段先编译和离屏验证，再进入下一阶段：

1. 完成模型、任务状态机、OpenWrt 协作者接口和两页 UI 架构。
2. 完成配置 schema v2、设置回显和状态快照回放。
3. 完成共享 AP 表、右侧工具栏、依赖状态和高级 Pin 弹窗外壳。
4. 完成 Paramiko SSH/SFTP、主机指纹、连接/断开和设备探测。
5. 完成依赖检测；用户确认后再实现在线 `opkg` 安装。
6. 完成 monitor 会话、远程进程和唯一工作目录事务。
7. 完成 Wi-Fi 扫描和 AP/客户端表格。
8. 完成 PMKID 全局/过滤抓包。
9. 完成定向握手；主动断连默认关闭，采用单确认（设置开关＋启动时如实说明），不另弹二次框。
10. 完成 WPS Pin 和 `.wpc` 恢复。
11. 最后实现独立的在线密码验证，并单独测试配置恢复。
12. 接入 22000 转换、结果查看、原始包保留和失败现场日志。

### 第一阶段验收标准

- OpenWrt 内部只有 `常规抓包`、`抓包设置`两个标签。
- 常规页共享一份 AP 表，右侧集中显示模式、频段、扫描、常规抓包、PMKID、Pin 和猜密码入口。
- 设置页具备 SSH、设备信息、依赖、抓包和密码字典分组。
- 未实现后端的按钮必须禁用或明确显示“需要连接/探测”，不能伪装成功。
- AP、设备、依赖、进度和任务快照可用模拟数据回放。
- 页面释放重建后服务快照不丢失。
- 深色/亮色主题、高 DPI、小窗口和滚动布局正常。
- 页面不 import Paramiko；平台层不 import 页面。
- 架构冒烟测试不执行 SSH、UCI、opkg、无线抓包、主动断连、WPS 或密码验证命令。
- 所有修改的 Python 文件通过 `py_compile`，并扫描 `�`、`??` 和反向依赖。
- 发布构建检查 `themes/page_partials` 的抓包 QSS真实路径，并收集 Paramiko 及其依赖。

### 后续记录

- MintToolBox 详细扫描结果：`C:\Users\CC\Desktop\Work\Win_box\MintToolBox\AGENTS.md`。
- 当前 WinBox 抓包骨架和接入状态也记录在该文件的抓包迁移章节之前的工作树中。
- 本章节如与新确认的用户要求冲突，以用户最新要求为准，并及时更新本文。

### 当前尚未实现功能清单（2026-09-03）

以下内容已经在界面或架构中预留，但尚未接入真实执行逻辑。未实现按钮必须保持禁用，
或明确提示“需要连接/探测”，不能显示为已经可用。

#### OpenWrt 连接和设备探测

- 无线 radio 与实际 `phy` 的映射目前在扫描开始时通过 `iw dev` 的活动信道确定；没有可唯一确定的对应项时拒绝扫描，不猜测 radio。
- 更完整的 monitor 能力探测和断线自动恢复尚未实现。

#### OpenWrt 传输和工作目录

- 正在增长的 PCAP/CSV 文件安全同步。
- 文件同步重试和跨进程失败现场持久化。
- 不实现 Linux NFS/UFW 方案；Windows 默认只使用受控 SFTP。

#### OpenWrt 依赖管理

- 通过 SSH 检查 `aircrack-ng`、`airodump-ng`、`aireplay-ng`、`hcxdumptool`、`reaver` 等依赖。
- 检查依赖版本、命令是否真正可执行和 OpenWrt 系统是否支持。
- 根据已启用功能生成准确的依赖清单。
- `opkg` 在线安装缺失依赖。
- 安装前主线程确认，worker 内禁止创建弹窗。
- 安装过程超时、取消、退出码和错误输出处理。
- 安装后重新探测依赖状态。
- 不修改、不降级、不永久替换 OpenWrt HTTPS 软件源。
- 不在“下载依赖”动作中隐式安装 SFTP 服务。

#### OpenWrt 无线环境

- 保存被修改的无线配置快照：当前扫描只以 `iw` 创建独立 monitor，不修改 UCI，故没有 UCI 快照；后续需要修改无线配置的功能必须先实现唯一快照和恢复。
- SSH 断线时远端临时资源的恢复日志和下次连接恢复尚未实现。
- 不删除 `wireless.default_radio*`。
- 不删除其他软件或用户创建的 monitor 接口。
- 恢复失败时记录具体配置项并给出处理建议。

#### Wi-Fi 扫描

- CAP 和 WPS 信息尚未随扫描同步；当前按 `refresh_seconds` 增量同步 CSV，更新 AP、客户端、BSSID、SSID、信号、信道和加密信息。
- 当前已按秒显示扫描倒计时和已发现信号数；扫描总时长由 `scan_seconds` 真实控制。

#### PMKID 抓包

- 全局和手动过滤模式尚未完成真实设备验收。
- 远端工具输出解析和运行中 PCAPNG 增量同步。
- 当前实现明确不启用 `--active_beacon`；后续如改变该策略必须作为主动操作重新确认。
- PMKID 抓包进度和“无新结果超时”。
- 所有选中 AP 完成后自动结束。
- PCAPNG 内容验证和目标完成状态识别。

#### 定向 WPA/WPA2 握手

- 单目标被动定向任务已完成代码与隔离验证：恰好选择一个已扫描目标、固定信道、有限时长、取消、原始 CAP 同步、页面进度与目标状态回放、临时资源清理；尚待真实设备验收。
- 对选中 AP 逐个执行定向握手捕获（已完成：多目标批量任务，逐个抓取、最多 3 轮，已出可跑包结论的跳过，单目标失败记因继续下一个，取消/SSH 中断保留已完成部分；每目标独立 monitor/接管/产物命名，进度显示第 X/Y 个与轮次；worker 独立消息通道逐条播报目标开始与结局——开始报第几/总数与轮次，结束按结论级别分别报 success/warning/error，离屏验证通过）。
- 客户端列表同步和目标状态更新尚未实现（任务中途新上线客户端暂不纳入去认证）。
- 主动 deauth 已实现未实战：设置开关默认开启、启动确认按开关如实分支（单确认，不另弹二次框）；定点 `-c` 永不广播、每轮 5 发、间隔 20 秒、客户端间歇 1 秒、上限 8 客户端、短命令无需 PID 跟踪、取消即停；只跑自有/授权网络；与 Mint 原版逐项对齐后仍在当前 mt76 设备上触发本机断线（被动 H 同链路正常，上游 mt76 issue 为注入致崩），判定为驱动 TX 路径问题，暂停该设备上的断连实验。
- 握手结果内容识别尚未接入。

#### WPS / Pin

- 快速秒 Pin。
- 普通 Pin。
- 离线 Pin/Pixie Dust。
- 秒 Pin、离线 Pin和普通 Pin组合流程。
- Reaver 远程启动、输出读取和结果解析。
- Pin 速率、超时、攻击时间和攻击轮数真实生效。
- 附加参数白名单和安全解析。
- 伪装 MAC 校验和执行。
- Pin 顺序、随机顺序和部分 Pin 真实生效。
- `.wpc` 进度保存、恢复和损坏校验。
- Reaver 远程 PID 所有权、停止超时和清理。
- WPS 结果 TXT 保存和结果状态回放。

#### 在线密码字典验证

- 读取和校验 Windows 本地密码字典。
- 密码数量统计和路径变更回显。
- OpenWrt 临时 STA、网络接口和防火墙配置事务。
- 修改前唯一备份并确认备份成功。
- 逐个候选密码验证目标 SSID/BSSID。
- 连接状态、地址、目标 BSSID 和目标 SSID 的联合判断。
- 候选密码不写入日志、不显示在普通控制台。
- 取消、超时、SSH 断线和异常时的配置恢复。
- 恢复失败现场记录和用户提示。
- 该功能必须保持独立高风险入口，不能混入普通抓包任务。

#### 抓包结果和格式转换

- PCAPNG/CAP 文件有效性检查。
- PMKID、EAPOL 和握手结果识别（已完成：CAP 本地 EAPOL M1-M4 结构匹配，complete/m1m2/pmkid/partial/none/unknown 六种诚实结论，nonce 一致性校验，任务结束语与目标状态按结论区分；M1-M4 完整或 M1+M2 或单 PMKID 即判可跑包；零 EAPOL（none）和凑不出组合（partial）的包不落盘（无密码学价值，用户明确要求不保留）；无法解析（unknown）的包不能证明无价值，保守保留；完整密码学验证仍以跑包为准，PMKID 内容识别与 22000 仍待实现）。
- 生成现代 Hashcat `22000` 文件（已完成 H 部分：M1+M2 写 `00` 行、M2+M3 写 `02` 行、单 PMKID 写 `01` 行，行格式按官方规范九字段，RC 相等才写 EAPOL 行；尊重 `generate_22000` 开关；隐藏 SSID 拒绝并说明原因）。
- 转换器选择：OpenWrt 远端转换或合法、可执行的 Windows 外部工具。
- 转换工具版本与 `hcxdumptool` 兼容性检查。
- 转换失败时保留原始 PCAPNG/CAP。
- HCCAPX 仅作为兼容输出，不作为主格式。
- AP MAC、SSID、客户端和多个结果的正确关联。
- 结果文件安全命名（已完成：非法字符、保留名、空 SSID、隐藏网络、重名 `__2`、长度截断；H 按信号名落 `.cap`、P 按信号或 `pmkid-频段-会话` 落 `.pcapng`）。
- 原始文件、转换文件、日志和最终结果分目录管理（已完成一半：会话中间产物改放 `%LOCALAPPDATA%\WinBox\capture-work`，成功清理、失败保留并在错误信息中给出位置；最终产物落输出根目录；22000 与日志分目录仍待实现）。
- 任务结束后按 `auto_open_dir` 设置决定是否打开目录。

#### 服务状态、页面和生命周期

- `CaptureService` 真实任务启动、取消和完成流程。
- `CaptureTaskController` 与实际 worker 的连接。
- 任务状态：`STARTING`、`CAPTURING`、`STOPPING`、`FAILED` 的真实使用。
- 当前任务类型、session ID、进度、错误和产物快照。
- 页面重建后回放设备、AP、任务进度和结果。
- 主窗口隐藏、托盘运行和程序退出时的安全清理顺序。
- 后台任务中的异常结构化返回，不能吞掉后伪装成正常结束。
- 所有耗时 SSH、SFTP、远程命令、文件解析和转换都不能运行在 Qt 主线程。

#### 当前仅完成的架构能力

- 左侧独立“抓包”按钮和主窗口 `QStackedWidget` 动态页面。
- 外层 `Windows 本机抓包`/`OpenWrt 远程抓包`两个标签。
- OpenWrt 内部`常规抓包`/`抓包设置`两个标签。
- 常规页共享 AP 表、右侧工具栏、进度区域和动作入口。
- 设置页 SSH、设备、依赖、抓包和猜密码分组外壳。
- 高级 Pin 参数弹窗外壳。
- OpenWrt SSH 密码/未加密私钥认证、主机 SHA256 首次指纹确认与变化对比替换、连接/断开状态回放。
- OpenWrt 系统、架构、radio、内存、存储、SFTP 和抓包命令只读探测。
- Windows 凭据管理器保存按地址、端口、用户名隔离的 SSH 密码，密码不写入 JSON 或日志。
- 单次 Wi-Fi 扫描：临时 `iw` monitor、按会话 PID 管理 airodump-ng、CSV 原子 SFTP 同步、AP/客户端解析、结束后删除本任务 monitor 和远端目录。
- 被动 PMKID 全局/过滤任务：安全过滤文件、有限总时长、启动前校验 monitor 状态、原始 PCAPNG 同步、页面进度、取消和临时资源清理；目标频段无空闲 radio 时同样经主线程二次确认后接管（跳频需要信道自由）；远端启动改用 `/dev/null` 标准输入；早退自动采集无线诊断（iw/ip/进程/dmesg/logread）。hcxdumptool 6.2.4 在当前 mt76 设备上初始化失败（报错与上游 mt76 issue 逐字节一致，驱动侧问题；同链路 airodump 正常），P 在此驱动暂不可用，内容识别与 22000 仍待实现。
- 远端进程按 PID 与 `/proc` 启动标记双重确认所有权；停止失败保留句柄，禁止 `killall` 和 PID 复用后的误操作。
- SSH 短命令退出后继续收尾排空（宽限收飞行中的输出分段），避免截断导致解析丢键（如 phy 或信道凭空消失）；`iw dev` 视为不可靠快照，关键缺失时重试 3 次；以 sysfs phy 清单为独立基准校验完整性（某设备固定先吐 phy#1，截断恒丢 phy#0），持续缺失走单接口重建兜底；phy 缺失报错附带输出摘要；快照落盘前脱敏 `key` 字段。
- monitor 创建后立即登记所有权；删除失败保留恢复记录，任务主体和清理异常会合并反馈，不吞掉原始失败。
- SSH 中断时任务直接报连接断开，不再级联三种报错；每次连接成功顺手回收残留 wbmon 接口并计数。
- 单目标被动定向任务：页面单选校验与主线程确认、服务互斥与进度、抓包工具自行调谐信道（不再用 `iw` 预切，部分驱动会拒绝预切）、调谐结果 fail-fast 校验、有限时长、取消、原始 CAP 同步、目标部分结果/失败/已完成状态回放；目标频段无空闲 radio 时经主线程二次确认后可安全接管（先快照无线配置再 `wifi down/up`，不删不改任何 UCI，关闭/恢复带轮询确认，恢复失败自动采集无线诊断并给出手动命令，快照与接管记录落盘到任务目录）；H 单目标被动流程已在真实设备验证通过（空闲 phy0，任务完成、原始 CAP 同步；EAPOL 初筛结论待用户回传）；尚待验证：接管实战、主动断连与内容识别。
- 空闲 radio 识别与优先选择：探测时用 `iw dev` 解析每块 phy 的接口与信道并标记 `free` 状态；硬件在但两种独立读取都看不到网卡实例时同样视为空闲（连硬件未知才保守按占用）；扫描/POI/定向任务优先在支持目标频段的空闲 radio 上建 monitor，可对任意信道自由抓包且不扰动路由器自身无线；无空闲 radio 时回退到按业务信道频段选择并给出明确提示，不修改 UCI、不删除任何无线接口；逻辑与隔离验证通过，S 已在真实设备验证通过（空闲 phy0），H/P 尚待真实设备验收。
- 结果文件组织：会话中间产物（CSV、过滤表、快照）改放 `%LOCALAPPDATA%\WinBox\capture-work`，成功自动清理、失败保留并在错误信息中给出位置；H/P 最终产物按信号名安全命名后落到输出根目录；扫描 CSV 不再记为持久产物。
- 独立配置 schema v2、普通字段标准化和敏感字段排除。
- OpenWrt 数据模型、任务互斥模型、远端 PID/无线/工作目录/转换器接口外壳。
- 页面主题、数字输入框样式、高 DPI 滚动和离屏构造验证。

本清单中的“未实现”项目只有在对应后端、配置和界面三处同时完成并经过验证后，才能从此处移除。

### 当前界面调整记录（2026-09-03）

- 外层抓包页面继续保留 `Windows 本机抓包` 和 `OpenWrt 远程抓包`两个平台标签，但标签
  改为左侧纵向排列，减少顶部横向标签占用和上方空白。
- OpenWrt 内部仍严格只有 `常规抓包`、`抓包设置`两个标签，使用顶部横向标签。
- `常规抓包`采用左侧 AP 表和信息反馈区、右侧紧凑操作栏布局。
- 右侧操作栏的模式、频段、扫描、常规抓包、PMKID、Pin 和猜密码按标题、输入框、按钮
  连续排列，不为每个动作额外创建大卡片，避免小窗口和高 DPI 下控件被裁切。
- 信息面板不再作为抓包主页面的独立外层右栏，而是放入 OpenWrt 常规抓包页左侧内容区。
- 页面布局重排后，样式管理器不得继续引用已删除的外层 `right_panel`；宽度和间距由当前
  页面布局与 QSS 统一控制。
- 外层平台标签显示名称固定为 `网卡抓包` 和 `路由器抓包`，不得恢复为 Windows/OpenWrt
  技术名称；标签栏使用窄的左侧纵向布局，中文按字符从上到下绘制，不旋转 90 度。
- OpenWrt 内部标签仍固定为 `常规抓包` 和 `抓包设置`，不能拆成五个顶层标签。
- 抓包页面顶部不保留无意义的大块空白；外层标签页边距为零，内容从顶部开始布局，避免
  页面上边框被裁切或被空白区域推离可视区域。
- 常规抓包右侧命令面板在 140px 基础上增加约三分之一，最大宽度调整为约 186px；保留
  紧凑结构，同时给数字输入框和长按钮提供更自然的显示宽度。
- OpenWrt 常规页的任务名称和进度条使用同一水平行，任务详情通过 tooltip 保留；该行放在
  AP 表下方、信息反馈面板上方，信息反馈面板固定处于左侧内容区最下方。
- 空闲时任务名称和进度条整行隐藏，不显示“当前没有任务”或无意义的 `0%`；扫描、抓包、
  多目标处理或停止清理等真实任务运行时才显示任务名称和进度。
- AP 表/进度区域与底部信息窗口之间使用可拖动的纵向 `QSplitter`，用户可手动调整信息窗口高度。
- AP 表与进度条所在的上部区域顶部对齐，不因 `QSplitter` 余量把表格垂直居中或把进度条
  拉高；AP 表按内容封顶（最多 15 行内部滚动），进度条纵向固定为标题加 8px 进度条的
  内容高度，剩余空白留在信息窗上方。
- 右侧操作栏按操作流程合并为四个紧凑 `QGroupBox`：`工作条件`包含模式和频段，`信号扫描`
  包含扫描时间和扫描按钮，`握手抓取`包含单目标超时、常规抓包和 PMKID，`其他方式`
  包含 WPS/Pin 和在线密码验证。不要恢复为 7 个平级边框。
- 外层纵向平台标签只绘制一次逐字中文，必须先清空 Qt 默认标签文字再自定义绘制，禁止
  默认旋转文字与自定义文字叠加。为减少“框套框”，外层平台页、OpenWrt 内层页和 AP 表
  不绘制整圈容器边框；保留右侧操作分组边框、表头分区和底部信息区域必要边界。
- 外层平台标签栏进一步收窄到约 46px，中文字符使用约 18px 的紧凑行距。外层平台标签和
  OpenWrt 内部两个标签统一参考设置页分类导航：普通态透明，选中态使用圆角高亮矩形，
  不使用旋转文字、左侧色条或底部下划线。
- 右侧操作栏四个阶段之间保留约 10px 间距，组内约 5px；字段标签弱化，分组标题和操作按钮
  保持更高视觉权重。时间标签与数字框上下排列，不在窄栏里强行挤成一行。
- 常规抓包右侧命令面板内的操作按钮使用约 24-26px 紧凑高度；减少的高度用于保留分组
  之间的留白，不影响其他主页面按钮尺寸，也不能把组间距重新压缩掉。
- 在线密码验证在“其他方式”中使用低饱和琥珀色风险提示，不使用大面积红色，也不能和
  普通扫描按钮具有完全相同的视觉语义。
- 抓包页两级标签必须有明确颜色层级：左侧平台导航使用更明显的蓝灰高亮，OpenWrt 顶部
  功能标签使用较轻的中性高亮。亮色主题下外层选中标签继续使用深色文字，禁止退回 Qt
  默认的白色 `HighlightedText` 导致文字与浅色背景对比不足。
- 抓包信息栏的文字缩放标签和按钮使用右下角悬浮小背景，只占控件自身宽度，不创建占满
  信息窗口的底部工具栏；缩放控件不得压缩文本区域高度或造成最后几行文字被裁切。
- 抓包信息栏悬浮缩放块直接贴住信息框右下内边缘，不受文本 viewport 内边距影响；两个
  图标按钮使用独立零内边距样式，图标必须在 26px 按钮中水平和垂直居中。
- 抓包信息框使用自动换行，完全禁用横向滚动条，不保留底部槽位，并取消底部文本内边距；
  信息文字区域应直接延伸到窗口底部。该规则只用于抓包页，不改变下载页和更新页信息框。
- 抓包设置中的 Windows 本地路径使用 WinBox 统一的“路径输入 + 选择按钮”交互：结果目录
  SSH 私钥、密码字典、WPC 恢复文件均使用无文字的主题图标按钮；不提供无必要的“打开”
  按钮。OpenWrt 远端 POSIX 工作目录不能调用 Windows 文件夹选择器，只保留文本输入和
  明确 tooltip。
- 抓包设置的本地路径输入框显示解析后的绝对路径，配置保存时再转换为 `{APP_DIR}`、
  `{USER_DOWNLOADS}` 等便携路径；远端 POSIX 路径保持原样，不做 Windows 路径转换。
- 抓包结果目录遵循下载设置同类规则：用户选择或手工输入的是基础目录，WinBox 自动在其下
  使用 `winbox抓包`；如果末级已经是 `winbox抓包` 则不重复追加。界面回显最终绝对路径，
  配置保存最终便携路径。
- OpenWrt 远端工作根目录属于内部实现，普通用户无需设置；界面隐藏该字段，内部固定使用
  `/tmp/winbox-capture/<session-id>/`，每个任务只清理自己的会话子目录。
- “抓包依赖”指安装到 OpenWrt 路由器的 `aircrack-ng`、`hcxdumptool`、`reaver`、SFTP 等，
  Windows 控制端不安装 MintToolBox 的 APT/NFS/UFW 依赖；界面标题和说明必须明确目标设备。
- `抓包设置`页使用“左侧滚动设置表单 + 右侧信息窗口”布局。右侧必须复用常规抓包页
  `InfoPanel` 的主题、悬浮文字缩放和日志级别，用于显示 SSH 登录、设备探测、SFTP、
  路由器依赖检查/安装及错误信息；两个信息窗口都订阅常驻 `CaptureService` 消息。
- 抓包信息窗口中的成功结果使用主题适配绿色，尤其 SSH 登录成功、设备探测完成、依赖
  安装完成等最终结果；普通过程信息保持正文色，警告和错误继续使用琥珀色/红色。
- 密码认证没有填写且 Windows 凭据管理器也没有已保存密码时，必须在主线程直接阻止登录，
  明确提示需要输入 OpenWrt SSH 密码；不能发起连接后只显示笼统的 Authentication failed。
- SSH 密码输入框默认使用圆点隐藏，右侧提供无文字的主题图标按钮；用户可切换显示/隐藏，
  该操作只改变当前控件显示，不得保存、打印或记录密码。
- SSH 密码认证提供“记住密码”开关。开启时密码只保存到当前 Windows 用户的凭据管理器，
  `capture_settings.json` 仅保存开关、地址、端口和用户名；关闭时删除对应凭据。凭据键必须
  按地址、端口和用户名隔离，私钥认证不显示或保存密码。
- SSH 登录按钮进入连接/断开状态时不得让焦点自动跳到下方路径输入框；设置页必须保留
  原滚动位置。登录和登出使用不同但克制的颜色语义，连接中使用禁用中性色。
- 密码认证登录成功后，地址、端口、用户、认证方式和密码输入本体保持锁定，但“显示/隐藏
  密码”和“记住密码”仍可操作；连接中或断开中才临时禁用这两个控制项。
- SSH“认证方式”位于凭据字段上方：选择密码时只显示密码输入框，选择私钥时只显示私钥
  路径和文件按钮。两种凭据不得同时显示；切到私钥时清空进程内旧密码，当前私钥模式仅
  支持未加密的 OpenSSH/PEM 私钥。
- `抓包设置`页使用“左侧滚动设置表单 + 右侧信息窗口”布局。右侧必须复用常规抓包页
  `InfoPanel` 的主题、悬浮文字缩放和日志级别，用于显示 SSH 登录、设备探测、SFTP、
  路由器依赖检查/安装及错误信息；两个信息窗口都订阅常驻 `CaptureService` 消息。
- SSH 密码输入框默认使用圆点隐藏，右侧提供无文字的主题图标按钮；用户可切换显示/隐藏，
  该操作只改变当前控件显示，不得保存、打印或记录密码。
- “打开包存储目录”按钮独立放在“其他方式”组下方（取结果入口，不属于抓包手段）；
  该按钮比普通动作按钮高三分之一；会话跑出已验证的可用产物（可跑包 CAP/22000）
  时按钮置绿（QSS 用 `hasCaptureResult` 属性区分，深浅两版配色），断开连接后快照
  清空自动恢复原色。多目标任务中途已有目标出可用包时靠快照 `has_verified_result`
  标记提前变绿（后端逐目标播报的 success 级别与可跑包结论一一对应，服务见到即置位），
  不用等任务结束。
- AP 表目标选择走右键菜单：全选、反选、条件勾选、取消所有选择；开放无密码网络不计入
  全选（Qt 不原生绘制表头复选框，手绘方案已验证不可行，先不做）。
- 有客户端的 AP，其 MAC/名称/客户端数三列用主题适配绿色区分并附带数量 tooltip；
  运行中的抓包按钮复用 SweepButton 引导视觉（蓝色边框 + 循环扫光），任务结束自动恢复。
- AP 表同批刷新只就地更新单元格，行不跳动；批量勾选冻结排序后做一次正确终排。
- 抓包任务启动时在信息窗播报目标（扫描报频段时长，PMKID/定向报信号名，定向附带被动/断连模式）。
- AP 表头和序号栏按字体收紧；右侧操作栏工作条件双下拉、秒 Pin 双按钮左右并排，省出纵向空间。
- setIcon 图标按钮必须走主题刷新入口（构造猜测不可靠），否则亮色下白色图标不可见。

### 管线步骤（已修正）
```
PRE:  验证签名 → 关闭进程 → 备份配置 → 更新前删除(非解压类)
CORE: 策略核心（extract_copy 在解压成功后内部执行 pre-delete）
POST: 更新后删除 → 额外复制 → 重命名 → 快捷方式 → 添加防火墙规则(LocalGPO) → 恢复备份
      （清理下载包由 UpdateWorker 在后置脚本成功后再执行，确保收尾失败时保留安装包）
```

### 顺序保证规则
- **备份必须先于所有破坏性操作**：`backup_keep_paths` 在 `pre_delete_paths`、`delete_old_dir`、复制之前执行。
- **extract_copy 的 pre-delete/delete_old_dir 必须在解压成功后**：先解压到临时目录，成功后再删除+复制，防止压缩包损坏时旧文件已删导致数据丢失。
- **非解压类策略**（run_installer/multi_target_copy/custom_script）pre-delete 仍在共享 PRE 阶段执行（下载包已在磁盘，不涉及解压验证）。
- **核心执行失败必须恢复备份**：调用 `_restore_keep_paths` 再 `_cleanup_backup_context`，不能只清理不恢复。

### 跨线程弹窗规则
- Worker 线程（`QThread`）内**禁止创建 QDialog/QWidget**（静默失败或崩溃）；所有确认弹窗在主线程完成后再启动 worker。
- 主线程修改配置（如 `verify_signature=False`）必须同步写回 `row_data["node"]["update"]`，否则 worker 重新读取时读到旧值。

### 修改管线代码前检查清单
1. `grep StrategyExecutor.execute(` 找所有调用方，确认是否传 `parent`、是否在 `QThread` 中运行。
2. 静态方法确保不会在子线程创建 GUI（`ConfirmDialog`、`QMessageBox`）。
3. 修改共享管线步骤顺序后，检查各策略处理仍正确（extract_copy 先解压后删除；其他策略 pre-delete 在核心前）。
4. config 在各组件间传递时确认是引用还是副本，改了副本原始数据是否同步。

## Directory layout

```
WinBox_python/
  main.py              # 入口
  scripts/             # 构建和宿主脚本
    build_release.py   # PyInstaller 构建脚本
    python_script_host.py  # 打包版 Python 用户脚本宿主
    script_host_main.py    # WinBoxScriptHost.exe 入口
  WinBox.spec          # PyInstaller 打包配置
  modules/
    __init__.py        # 干净空 init，无通配导入
    ui_main.py         # 生成文件，界面结构
    resources_rc.py    # 编译资源（勿手改）
    app_settings.py    # 运行时常量（MENU_WIDTH 等）
    app_functions.py   # 主题修正（setThemeHack）
    ui_functions.py    # 窗口行为（最大化、菜单动画、面板）
    icon_utils.py      # 图标颜色反转
    config_manager.py  # 配置文件管理
    interaction_guards.py  # 关键操作双击防抖
    network_policy.py  # aria2 RPC TLS/证书策略
    ui_scale_manager.py    # DPI 缩放管理
    update_settings_manager.py  # 更新全局选项持久化
    frameless_dialog.py     # 无边框弹窗基类
    aria2_downloader.py     # aria2 下载引擎
    version_checker.py      # 版本检测编排器
    settings_window.py      # 设置对话框
    config_services/        # 软件配置树、导入导出、代理预设
    download_services/      # aria2 子进程、JSON-RPC、任务模型
    update_services/        # 策略执行、解压、备份、防火墙、包扫描
    version_services/       # 脚本执行、版本比较、本地检测
    platform_services/      # 防火墙、UAC、进程、运行时
    common_widgets/         # 可复用公共控件
    widgets/custom_grips/   # 无边框窗口缩放手柄
    settings_pages/         # 设置窗口子页面（下载/全局/代理/更新/软件配置）
    main_pages/             # 主窗口页面（下载页、更新页及子模块）
  themes/                  # dark.qss / light.qss / settings_partials/
  config/                  # settings.ini, download.ini, software_items.json
  images/                  # icons/ images/ user_icons/icons_software/
  bin/                     # aria2/ curl/
  user_scripts/
    download_link/bat/     # 下载脚本（BAT）
    download_link/python/  # 下载脚本（Python）
    update/                # 更新脚本
    version_check/         # 版本检测脚本
    bat/                   # 辅助脚本
```
