# WinBox_python 维护规则

本文件只适用于 `WinBox_python/`。同时遵守仓库根 `AGENTS.md`；仅在处理抓包模块时读取抓包专项规则。

## 项目与入口

- WinBox 是 PySide6 Windows GUI 工具箱，入口为 `python main.py`。
- `modules/ui_main.py` 和 `modules/resources_rc.py` 是生成文件，无源 `.qrc`；除非没有正规替代方案，否则不要手改。
- 页面层 → 服务层 → 平台层/工具层；服务层和平台层禁止反向导入页面。
- Windows 专用命令、路径、权限和进程操作集中在 `platform_services`，当前不额外实现无需求的 Linux 行为。
- 新职责按业务域放入 `*_pages`、`*_services`、`*_manager` 等清晰目录，不堆进 `main.py` 或已有大文件。
- 文件超过 800 行时评估拆分；超过 1200 行时除紧急缺陷外不再追加新职责。

## 核心文件

- `main.py`：应用入口、`MainWindow`、主题切换编排。
- `modules/app_settings.py`：运行时常量。
- `modules/app_functions.py`：主题选中状态修正。
- `modules/ui_functions.py`：窗口、菜单和侧边面板行为。
- `modules/config_manager.py`：配置和可移植路径。
- `modules/network_policy.py`：WinBox 代理、系统代理、直连。
- `modules/interaction_guards.py`：关键操作防抖。
- `modules/frameless_dialog.py`：统一无边框弹窗。
- `modules/platform_services/local_gpo_firewall.py`：LocalGPO 防火墙。
- `modules/main_pages/`、`settings_pages/`：页面层。
- `download_services/`、`update_services/`、`version_services/`：业务服务层。

## 主题、侧边栏与组件

- 三种主题状态：默认主题、`dark.qss`、`light.qss`；切换链为 `toggleMainTheme()` → `applyThemeName()` → `applyThemeFile()` → `refreshSidebarIcons()`。
- 颜色、边框、背景和按钮视觉写入 QSS；Python 只维护结构、状态和业务。新增界面同时覆盖深色和亮色主题。
- 侧边栏图标必须继续使用 QSS `background-image`，禁止改为 `setIcon()`；折叠依赖裁剪、透明左边框和内边距组合。
- 标题栏等普通图标按钮可用 `setIcon()`：亮色图标走 `get_theme_icon()`；QSS 图标亮色走 `generate_dark_icon_file()`。
- 新增控件、页面或弹窗前，依次搜索 `common_widgets/`、`folder_dialogs.py`、`settings_widgets.py`、`dialog_form_helpers.py` 和相似页面；两处以上复用的结构抽为公共组件。
- 弹窗继承 `FramelessDialog`，禁止使用不跟随主题的 `QInputDialog` 和 `QMessageBox`。
- 字典文件/文件夹选择使用 Windows 原生 `QFileDialog` 静态入口，不设置 `DontUseNativeDialog`，不套公共弹窗主题；此类系统选择器不受上一条无边框弹窗要求限制。运行中只读列表应保留视图及滚动条启用，修改入口使用显式编辑许可。
- 新增公共组件时同步更新 `common_widgets/README.md`。
- 公共复选框回归必须核对弹出视图实际绘制的尺寸及勾选图像；模型值或 QSS 字符串正确不能替代绘制验收。
- 下拉框优先复用 `common_widgets/combo_box.py` 的 `CommonComboBox`；多选只扩展选择语义。弹出列表尺寸/间距统一维护 `themes/combo_popup.qss`，配色使用对应明暗片段，通过 `dialog_theme.combo_popup_stylesheet()` 加载，禁止再写页面专属下拉勾选样式；普通单选与多选应分别验证点击、键盘和状态回显。
- 可拖动高度的列表/表格复用 `common_widgets/resizable_list_panel.py`，先查 README 的 API 与样式键；页面独立保存显式高度偏好，禁止复制手柄类或保存隐藏页瞬时几何。复选框（含多选下拉的 item-view indicator）统一复用 `themes/checkbox_light.qss` / `checkbox_dark.qss`；弹出视图使用支持该样式的代理并随主题刷新，不另造图标或页面专用勾选样式。
- 用户不易理解或存在风险的设置项提供直白 tooltip，说明作用、影响、默认建议和风险。
- 界面调整按根目录规则先说明再直接实施，无需逐次确认；优先保持现有风格并复用公共组件，不扩大到无关界面。

## 配置、路径与执行一致性

- 运行期配置按功能拆分；项目内路径保存为 `{APP_DIR}`，下载目录优先 `{USER_DOWNLOADS}`，不得保存开发机绝对路径。
- 界面可显示解析后的真实路径，保存时转换回可移植路径。
- 界面显示、配置保存/标准化、执行器读取必须同时生效；不支持的功能隐藏或禁用，禁止只做界面或只保存配置。
- 删除、覆盖或替换前校验文件存在、格式/签名或压缩包可用；备份和恢复必须成对设计。
- 资源缺失不得崩溃，应使用占位、禁用或明确提示，并包含资源、原因和处理建议。
- 软件配置树继续支持完整拖拽、文件夹和下载项右键操作、独立编辑窗口以及启用状态；树保存于 `config/software_items.json`。

## 后台任务、日志与内存

- 主线程只负责界面和交互；下载、检测、脚本、外部工具与其他耗时操作放到后台，通过 Qt signal 或线程安全机制更新 UI。
- 后台任务必须具备超时、取消、异常捕获和最终清理；禁止工作线程创建 QWidget/QDialog，禁止把 `QThread.terminate()` 当正常停止方式。
- 版本检测和下载链接解析脚本统一经 `ScriptRunner` 启动；其 Python/BAT 入口必须配对使用平台层 `background_script_command()` / `background_script_options()`，从创建时就隐藏控制台，让普通 curl、cmd、PowerShell 子进程继承。不逐个脚本补窗口参数，不用定时器事后隐藏窗口。新检测脚本不得主动创建可见控制台；回归包含故意不写隐藏参数的多级子进程。安装、更新和 GUI 启动策略保持独立，不套用此规则。
- 页面释放不能误停仍由常驻服务管理的任务；常驻对象应有明确所有权，页面销毁时断开订阅并清理无用缓存。
- 失败日志记录软件/资源、动作、执行模式、原因和建议；详细异常写日志，界面提示给普通用户阅读。成功流程不写无意义流水账。

## 版本探测与下载链接

- 版本探测和下载链接脚本（`user_scripts/download_link/`）禁止调用 `api.github.com`（releases、contents、tags 一律不行）。未认证请求按出口 IP 限流，走共享代理必然触发限流。
- GitHub 版本探测使用重定向或页面解析：Release 取 `.../releases/latest` 跳转后的 tag，再按实际资产名构造下载 URL；分支文件列表取 Web 目录页并选数值最大版本。
- 单次运行只发最少请求并设置超时；失败返回非零退出码并说明资源、原因和建议，不静默给出错误版本或空链接。

## Python、中文与验证

- Python、QML、QSS、JSON 和 Markdown 使用 UTF-8；Windows 下写中文注释时不在 PowerShell 命令中直接嵌入中文。
- 新增类和主要函数用清晰中文说明作用、参数、返回值和副作用；关键判断解释原因，不写逐行翻译式注释。
- 修改 Python 后对所有改动的 `.py` 运行 `py_compile`，并扫描 mojibake、替换字符和异常连续问号。
- 新增设置项至少检查保存、取消、重新打开回显以及对应执行路径；涉及主题或缩放时再做对应离屏验证。
- 仅修改局部逻辑时执行相关编译和定向验证；不要自动运行完整构建。发布、依赖收集或打包逻辑变化时才运行 `python scripts/build_release.py`。
- 本机为无显卡虚拟机：GPU 相关测试失败直接忽略，不修、不追；验证只用 CPU/模拟路径。
- 无测试框架；常用命令：`python main.py`、`python -m py_compile .\main.py`。

## 打包交付

- 每次打包（包括测试包和正式发布包）都必须同步生成一份 ZIP 压缩包，无需用户再次提出要求；不能只交付 EXE 或发布目录。
- 每次新的打包交付（含测试包）前，必须将 `main.py` 中的 `APP_VERSION` 小版本号递增 1：默认只增加最后一段数字，保留 `alpha` 等后缀，例如 `2.0.3_alpha` → `2.0.4_alpha`；用户指定版本时以用户为准。同一次打包失败后的重试沿用已分配版本，不重复递增。版本必须在构建输入快照之前确定，确保源码、界面版本、EXE 文件属性、构建报告和 ZIP 文件名一致，禁止只给旧产物改名冒充新版本。
- 压缩包放在 `dist/`，文件名固定为 `WinBox_v{APP_VERSION}_YYYYMMDD_HHmm.zip`（时间精确到分钟），例如 `WinBox_v2.0.4_alpha_20261017_1830.zip`。版本号从本次构建使用的 `APP_VERSION` 读取，不在脚本中另写一份；下次打包前须确认发布入口与命名校验已同步此规则。内容取自本次构建的完整发布目录，包含运行所需资源和依赖，解压后可运行。
- 交付前验证压缩包完整性及必要文件；最终回复提供压缩包路径和大小。压缩或校验失败时明确说明打包交付未完成，不得宣称全部成功。
- 常规打包复用已校验环境的 PyInstaller 缓存，不重复安装依赖；`--clean` 显式重建缓存。发布目录每次重新生成，发布配置清理固定在脚本入口，禁止依赖手工修改副本。
- 默认保留冻结源码一致性、核心启动/宿主自检、资源清单及一次 ZIP CRC 校验；`--verify-full` 才运行扩展页面和联网示例，`--verify-strict` 才逐文件比对 Hashcat SHA256。离线依赖清单要求的安全哈希始终执行。
- 构建交付报告使用流水线实际阶段计时，区分冷构建、增量构建和人工附加验证，不把历史总等待时间直接当作同口径性能基线。
- 后台启动构建、打包或压缩进程时禁止弹出 Python 控制台窗口：使用 `pythonw.exe` 或 `Start-Process -WindowStyle Hidden` 分离运行，`stdout`/`stderr` 重定向到日志文件；构建状态与交付核对只读报告/日志，桌面不弹出任何窗口。

## 更新脚本工作目录

- `user_scripts/update/` 是随包只读资源目录，不写下载包、解压文件、临时文件或运行中结果。
- 自定义更新/后置脚本统一接收下载包、安装目录、目标目录、软件名称和可写工作目录 5 个参数；临时内容只放第 5 参数指定目录。
- 脚本返回真实退出码；后置脚本同步等待，非零、超时、缺失、提权失败均使本次更新失败。
- 管理员主脚本和后置脚本走同一 UAC 路径，并显式设置工作目录。
- 外部工具执行前检查存在和可执行性，错误提示说明缺少内容及建议。

## 更新管线顺序

```text
PRE:  验证签名 → 关闭进程 → 备份配置 → 更新前删除（非解压类）
CORE: 策略核心（extract_copy 解压成功后内部执行 pre-delete）
POST: 更新后删除 → 额外复制 → 重命名 → 快捷方式 → 添加防火墙规则 → 恢复备份
```

- 备份先于所有破坏性操作。
- `extract_copy` 必须先成功解压，再执行删除和复制；其他策略的 pre-delete 位于 CORE 前。
- CORE 失败必须恢复备份后再清理备份上下文。
- 下载包由 `UpdateWorker` 在后置脚本成功后清理，收尾失败时保留现场。
- 主线程修改的更新配置必须同步回实际传给 worker 的节点数据。

## LocalGPO 防火墙

- 持久规则统一通过 `modules/platform_services/local_gpo_firewall.py` 的公共接口维护；禁止业务代码直接写 Policies 运行键、调用 `netsh` 或 `New-NetFirewallRule` 创建持久规则。
- 流程为 IGroupPolicyObject 写策略源 → `Save()` → `gpupdate` → ActiveStore 验证；仅看到注册表字符串不算生效。
- 调用 `ensure_persistent_allow_rules()` / `remove_persistent_allow_rules()` 时使用稳定且唯一的 owner、解析后的绝对路径，并确认 EXE 存在。
- 防火墙修改需验证策略源、`gpupdate`、ActiveStore、UAC 取消/超时和旧规则清理。
- 发布包不依赖旧版外置 PowerShell helper。

## WinBox 自身更新发布（固定流程）

- 用户说“发布 WinBox 更新”或在 WinBox 更新上下文中说“发布”，指递增版本、构建完整 ZIP、校验、签名并发布到下述 Cloudflare 服务，不是 Git 提交或 GitHub 推送。
- 在 WinBox_python 目录使用唯一日常入口：`python scripts/release_app_update.py --notes-file <UTF-8更新说明文件>`。先整理本次真实改动，不伪造历史说明。
- 同次失败重试加 `--resume`，沿用 `build/app-update-logs/active-release.json` 分配的版本；`--build-only` 只生成并验证本地包。已校验的包可用 `python scripts/publish_app_update.py publish --descriptor <dist/*.release.json> --notes-file <说明文件>` 继续上传，不为网络重试重新打包或升版。
- 发布目标：R2 桶 `winbox-updates`；Worker `winbox-updates`；客户端入口 `https://winbox-updates.winbox-update-gateway.workers.dev/manifest`。地址配置以 `config/app_update.json` 和 `infra/update_gateway/wrangler.json` 为准，改网关需同步清单内的签名地址。
- 签名私钥和 R2 访问密钥存在 Windows 凭据管理器 `WinBox/Publisher/`，通过 `modules/platform_services/publisher_credentials.py` 读取。仅检查是否存在，禁止将密钥写入聊天、命令参数、日志或仓库。换电脑需恢复原凭据，不得自行换签名私钥。
- 发布器从线上已验签目录承接历史、文件基线和删除集合；完成文件上传与回读指纹校验后才条件切换线上清单。不手工覆盖 R2 同名发布物，不同内容不得沿用已发布版本号。
- 客户端只替换目录清单中变化的官方文件。`config`、用户数据和用户自行添加的文件不在覆盖范围；新设置按版本只补缺失值，不覆盖用户旧值。清单内的内置文件（含用户改过的）一律按官方版本更新，不再因自定义修改停止安装；替换与配置迁移失败必须回滚。
- 更新计划只涉及 `user_scripts/`、`images/`、`themes/` 等不占用资源时，就地完成事务替换并更新基线，不退出主程序、不重启；涉及主程序、DLL 或其他受占用文件仍走独立安装器的退出—替换—重启流程。就地安装同样保留备份、回滚与指纹校验。
- 交付时核对签名清单、历史目录和线上下载，给出 ZIP 绝对路径、大小和实际验证结果；网关只在路由或实现有变化时运行 `python scripts/publish_app_update.py deploy`。

- 仅发布资源或官方配置时使用同一入口：`python scripts/release_app_update.py --scripts-only --script user_scripts/<相对路径> --resource images/<相对路径> --official-config --notes-file <UTF-8说明>`。`--script/--resource` 可重复，只允许 `user_scripts/`、`images/`、`themes/` 等可原地替换目录；`--official-config` 携带当前 `config/` 下 4 份官方配置快照并按合并规则保留用户自定义项。仅提高资源批次，不递增 APP_VERSION、不重打主程序，不生成假冒新程序版本的整包。必须显式指定发布目标，不把开发者本地整个目录当成待发布变化。

## 云端发布存储与旧版本清理

- R2 桶 `winbox-updates` 的项目存储保护线为 1 GB（`1_000_000_000` 字节），统计全桶现有对象、本次新增上传以及元数据预留空间；这是项目的保守预算，不是 Cloudflare 免费配额或零费用保证。
- 完整包和资源批次发布统一经 infra/update_gateway/r2_publish.mjs：上传前校验 1 GB 上限，必要时先清理超出保留数量的旧版；新频道提交成功后每次都执行数量清理，不等容量超限。保留必需版本后仍超限则停止发布，不提高上限。
- 保留数量固定为：最新 1 版 alpha、最新 1 版正式版；同一版本的资源批次不额外计为新版本。取消“最近 24 小时额外保留”和“正式版全部保留”的旧规则。发布进行中临时保护当前签名频道和待发布版本及其依赖，成功后再收敛到上述数量；不得删除仍被当前频道引用的文件。离线依赖包、其他功能文件和未知对象不在清理范围。
- 只删除已确认超出保留数量的 alpha 或正式版 整包和目录清单，更新文件块必须确认不再被任何保留清单引用才可删除；最新目录内的历史记录保留。
- 发布和清理共用本地发布锁与 R2 写入租约。删除前在 `build/app-update-cleanup/` 保存完整恢复副本并校验指纹，记录计划和删除结果；执行前重查频道和目标标识，执行后回读总占用并验证当前发布仍可下载。
- 需要手动清理时使用 `python scripts/cleanup_app_update.py`；预览计划使用 `--dry-run`。命令自动读取凭据管理器，不在参数、日志或规则文件中写密钥。
