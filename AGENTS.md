# AGENTS.md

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
