# Win工具箱维护说明

## 项目定位

`win工具箱` 以 `Windows工具箱.bat` 为入口，提供软件下载、系统补丁下载、软件更新、系统设置和常用系统工具入口。

## 运行方式和编码

- 主入口：`Windows工具箱.bat`。这是 CMD 与 HTA 混合文件：CMD 段用 `start "" /b mshta.exe "%~F0"` 异步启动 HTA 后立即 `goto :EOF`，其余部分由 HTA/IE JavaScript 运行。不得恢复为 `for /F ('mshta.exe ...')` 等待式启动，否则资源管理器双击会留下整个运行期间都存在的 CMD 窗口。
- 隐藏启动入口：`Windows工具箱.vbs`，用于桌面快捷方式启动主 BAT。
- `Windows工具箱.bat` 是 GBK 编码、CRLF 行尾，开头必须保持 `<!-- ::`。不得直接用 UTF-8 编辑器、`apply_patch` 或 PowerShell 默认文本写入方式改写它。
- 所有中文 BAT 保持 GBK + CRLF；修改时应按 bytes 读取、GBK 解码、修改、GBK 编码写回，并检查没有 `\r\r\n`、`?` 或替换字符。
- 新增 PowerShell 脚本使用 UTF-8；现有 BAT 的实际编码优先于文件扩展名或编辑器猜测。

## 目录职责

```text
win工具箱/
  Windows工具箱.bat        主界面和运行编排
  Windows工具箱.vbs        隐藏窗口启动器
  config.ini               窗口大小、主题、系统类型、代理界面状态
  Script/
    下载/                  下载页面脚本及下载产物
      00/                  默认下载目录
      bin/                 curl、wget、网络配置、下载辅助脚本、防火墙脚本
    更新/                  更新脚本（已扁平化，直接位于本目录下）
       Share/              更新脚本共享的签名校验工具（sigcheck 及 SigCheck.bat）
    设置/                  系统设置、CloudflareST 和随附工具
```

`Windows工具箱.bat` 中的按钮通常调用 `shell('分类\\脚本.bat')`。按钮参数必须是相对 `Script\` 的路径，不能保存开发机绝对路径。`shell()` 必须从 `window.location.href` 解码并取得 HTA 所在目录，再以 `FileSystemObject.BuildPath()` 拼接 `Script\` 和相对参数；不能用 `window.location.pathname` 直接生成的 `directoryPath`，因为运行时可能是 `file:///...` URL，直接传给 `cmd.run()` 会导致所有下载/更新按钮报“系统找不到指定的文件”。修改一个按钮前，先确认目标脚本实际位于对应目录，并优先参考同一页面已有的按钮调用方式。

更新目录已扁平化：所有更新脚本直接放在 `更新\` 根目录（不再分 `自动更新\`、`手动更新\` 子目录），按钮路径与文件层级必须一致，一律写 `更新\脚本名.bat`（HTA 参数内为双反斜杠 `更新\\脚本名.bat`）。`软件自动更新.bat`（一键更新全部）和 `WinBoxGPO防火墙.ps1` 等辅助文件也在 `更新\` 根目录，与各更新脚本同级互相调用。移动更新 BAT 后必须重新检查所有 `id="update-*"` 且调用 `shell()` 的按钮目标是否存在；不要删除中间目录后只保留文件名。

## 主界面逻辑

1. CMD 段使用 `%~dp0` 作为启动目录，再调用本文件的 HTA 部分。
2. HTA 从根目录 `config.ini` 读取窗口尺寸、系统类型、主题、字体大小和两套代理输入框状态。
3. 系统类型决定隐藏哪些下载、更新和设置项：服务器系统隐藏客户端相关入口；桌面系统隐藏部分服务器不适用入口。
4. 下载页的代理开关保存到根 `config.ini`，同时写入 `Script\下载\bin\config.ini` 和 `config-NW.ini` 供下载脚本读取。
5. 只有 `os=虚拟机` 时，窗口加载才调用 `ensureDirectDownloadFirewall()`，窗口卸载才调用 `cleanupDirectDownloadFirewall()`；`os=主机` 或未知模式均不创建、不清理下载防火墙/IPsec 规则，也不应弹出相关 UAC。
6. 下载、更新、设置按钮分别进入 `Script\下载`、`Script\更新`、`Script\设置`。脚本自行用 `%~dp0` 定位相邻资源，不依赖调用者当前目录。

## 下载网络配置

`Script\下载\bin\config-NW.ini` 是“直连下载页”使用的网络状态：

- `proxyEnabled=false`：下载脚本清空 `http_proxy`、`https_proxy`、`all_proxy` 等环境变量，使用直连。
- `proxyEnabled=true` 且 `http=IP:端口`：`direct_network_config.bat` 校验 IPv4 和端口范围，设置本进程的 HTTP/HTTPS 代理环境变量。
- 该环境变量只影响 `call direct_network_config.bat` 后的当前下载脚本进程，不修改系统代理。
- 未保存 `proxyEnabled` 的旧配置兼容处理：只要 `http` 有值即按代理模式处理。

下载脚本应只读取自己需要的配置键，禁止把整个 INI 的每一行直接 `set "键=值"`。这会把注释、URL 或异常内容写入环境变量，导致路径和命令被污染。

## 软件下载脚本标准流程

所有软件下载脚本都必须按“准备环境 → 获取版本 → 用户确认 → 选择架构 → 下载 → 校验完整性 → 复制 → 成功退出”的顺序组织。修改旧脚本时先完整读懂原有流程，再只改需求涉及的步骤，不要为了统一界面而重写 URL、代理、签名校验或下载器。

### 1. 启动和准备环境

- 使用 `%~dp0` 定位脚本目录，不能依赖调用者当前工作目录，也不能保存开发机绝对路径。
- 启动时检查脚本需要的 `bin`、配置文件、PowerShell、wget、curl、resolver 和其它外部工具；缺少依赖时说明具体文件、原因和处理建议，并返回非零退出码。
- 配置读取只取当前脚本需要的键，禁止把整个 INI 每一行直接转换为环境变量。
- 下载目录不存在时自动创建；创建失败、路径无效或没有写权限时必须停止下载。
- 临时下载文件放在脚本的 `00` 目录或明确指定的工作目录，不能写入 `bin`、脚本资源目录或更新只读资源目录。

### 2. 网络和代理

- 先按 `config-NW.ini` 或脚本原有配置确定直连/代理模式，再启动下载器。
- 代理配置只影响当前下载脚本进程，不得修改系统代理；代理地址和端口必须校验。
- 随包的 wget、curl 和辅助脚本必须用 `%~dp0` 定位。
- 经过代理的请求必须容忍中间人解密：curl 统一带 `-k`（共享 helper 已内置 `--insecure`），wget 统一带 `--no-check-certificate`；BAT 里直接调用 `curl.exe` 的同样必须带 `-k`，否则 Tor 类代理下必报证书错误（curl 60）而无法下载。
- 代理只保证 HTTP 方案可用；wget 不支持 SOCKS，SOCKS 下载必须走 curl（`socks5h://`）并用 `-C -` 续传。新增代理类型支持时同步改 GUI、配置落盘和下载器分支，不许只改一半。
- 下载命令要保留实时进度输出；不能把 stdout/stderr 全部重定向到日志后等下载结束才显示。需要记录日志时必须同时保留用户可见输出。
- 使用 `--no-check-certificate` 或 `-k` 时必须保留其它可用的完整性保护，例如官方签名、哈希或远端文件大小校验，并在失败提示中说明风险。

### 3. 获取最新版本

版本检测必须发生在正式下载前：

1. 从官方页面、重定向地址或现有 resolver 获取最新版本号、标签和下载 URL。
2. 能读取本机安装版本时，同时显示本机版本和官方最新版本，并正确处理“已经是最新版本”的分支。
3. 版本页面、重定向地址、版本号或 URL 解析失败时不得进入下载阶段；提示失败资源、可能原因和建议检查的网络/代理配置。
4. 任何场景禁止调用 `api.github.com`（releases、contents、tags 一律不行）。未认证请求按出口 IP 限流，走共享代理必然触发限流。Python 使用 HEAD 跳转并从最终 URL 解析 tag；BAT 使用 `curl -w "%{url_effective}"` 或等效重定向/页面解析方式，按实际发布资产名称构造下载 URL。
5. 版本检测产生的临时页面和解析文件放到 `%temp%`（文件名带随机数防冲突），成功后清理；失败时保留有助于排查的文件，不能误删下载中的安装包。禁止写入脚本目录，禁止 `del temp*` 这类前缀通配删除。
6. 版本探测失败只允许有限重试（一般不超过 3 次、带等待），之后返回非零退出码并暂停留屏；禁止用 `goto` 回版本入口的无条件死循环。
7. 括号块内的 `echo` 文案禁止出现半角括号，否则 cmd 解析错位会导致脚本直接中止（退出码 255、无提示闪退）。
8. HTML 解析优先使用稳定锚点（`releases/tag/`、`blob/<分支>/` 路径，取数值最大），解析失败必须明确报错，不得进入下载阶段。

### 4. 下载确认和动态倒计时

版本信息显示后，必须先询问是否开始下载。统一使用 `Script\下载\bin\confirm_with_countdown.ps1`，禁止新脚本使用原生 `choice /t` 实现倒计时。

- 提示文字只输出一次，倒计时只更新数字，显示 `10 9 8 7 6 5 4 3 2 1`。
- `Y` 立即继续，`N` 取消；无输入到期后使用默认选项。
- 默认选择必须在提示中明确说明，例如“10 秒后自动开始下载”。
- 共用工具返回码固定为：`0` 表示 Y/默认继续，`1` 表示 N/取消，`>=2` 表示工具或 PowerShell 执行失败。
- BAT 调用后必须立即保存 `errorlevel`，不能把工具失败误当成用户取消，也不能让取消静默闪退。
- 用户取消要显示“已取消下载”并保持窗口可读；倒计时工具失败要说明辅助脚本或 PowerShell 出错，并返回非零码。

### 5. 系统架构选择

只有官方实际提供多个架构资产时才显示架构选择。架构判断必须优先考虑 WOW64：

- `PROCESSOR_ARCHITEW6432` 已定义时按 64 位系统处理。
- `PROCESSOR_ARCHITECTURE=AMD64` 或 `ARM64` 时按 64 位系统处理。
- 其它明确为 `x86` 的环境按 32 位系统处理。

双架构软件的提示必须随系统架构动态变化：

```text
当前系统：64 位
默认下载：64 位版本
按 Y 下载 64 位版本；按 N 下载 32 位版本
```

32 位系统时反向显示。`Y` 或倒计时默认下载匹配当前系统的版本，`N` 直接下载另一架构；不得生成官方不存在的资产 URL。系统架构选择分支完成后必须立即返回，不能在下载失败后落入另一个架构分支。

以下情况跳过架构询问：软件只有一个官方架构、安装包本身不区分架构、或脚本文件名已经固定 Windows 更新目标架构。只有 x64 的软件必须明确说明没有官方 32 位包，不能伪造 32 位选项。

### 6. 下载、续传和完整性判断

- 下载命令必须检查退出码，并设置合理的重试次数、重试间隔和网络超时。
- 支持断点续传时使用 `wget -c` 或等效功能；断网产生的临时文件必须保留，重新运行时允许继续下载。
- “文件存在”或“文件非空”不能单独证明下载完成，尤其不能把 250 KB 的半截文件复制到最终目录。
- 最低完整性检查是：文件存在、非空，并且能取得官方远端 `Content-Length` 时，本地大小必须与远端大小完全一致。
- `416 Requested Range Not Satisfiable` 只有在本地文件大小已经等于远端完整大小时，才可以视为续传目标已完成；不能仅凭 416、文件存在或非空放行。
- 有官方签名、哈希或校验清单时应优先使用。签名链异常、哈希不匹配、远端大小不一致都不能报告下载成功。
- 检查失败时说明是网络中断、文件未完整、签名/哈希异常或远端大小获取失败，并保留临时文件供下次续传或排查。

### 7. 复制、成功和失败处理

只有完整性检查通过后才能复制：

1. 将临时文件复制到最终下载目录。
2. 检查 `xcopy`、复制命令或文件移动命令的退出码。
3. 检查最终文件存在、非空，并在有远端大小时再次确认大小一致。
4. 复制和最终校验成功后才清理 `00` 临时目录。

成功提示应显示最终保存路径；成功后的窗口使用动态倒计时自动退出，不能使用无限等待的 `pause`。失败路径可以暂停，方便用户查看错误，但必须返回非零退出码；失败时不得清理可续传的临时文件，不得显示“下载完成”。

### 8. 按下载脚本类型处理例外

- **普通 wget 软件脚本**：版本检测 → 下载确认 → 架构选择（如适用）→ 实时下载/续传 → 完整性检查 → 复制和最终校验 → 成功倒计时。
- **官方安装包 curl 脚本**：使用 resolver 获取官方 URL，使用随包 curl/进度脚本下载，按脚本原有要求执行 Authenticode 或其它签名校验。
- **Windows 更新脚本**：版本和架构由文件名或参数固定，不重复询问架构；仍必须执行版本解析、下载失败检查、文件完整性检查和最终复制校验。
- **火狐扩展等多选脚本**：菜单选择可以保留，但每个扩展都必须单独检查下载退出码、文件存在和非空状态；任何一个失败都不能显示“全部下载完成”。
- **不区分架构的软件**：跳过架构步骤，但不能跳过版本确认、下载退出码、完整性检查和最终复制校验。

## Windows 防火墙和 LocalGPO

### 核心原则

- gpedit.msc 读取的是本地组策略源 `%SystemRoot%\System32\GroupPolicy\Machine\Registry.pol`。`HKLM\SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules` 只是 `gpupdate` 应用后的运行结果。
- **禁止用 `reg add` / `reg delete` 直接维护上述 Policies 运行键。**直接写运行键的规则可能暂时生效，但 gpedit 看不到，后续 `gpupdate` 也可能覆盖或留下无法从策略源清理的残留。
- 需要出现在 gpedit 的规则统一通过 `Script\更新\WinBoxGPO防火墙.ps1` 写入。该 helper 使用 `IGroupPolicyObject` 修改 `Registry.pol`，保存后执行 `gpupdate /target:computer /force`。
- 规则是否“存在”和是否“实际生效”是两层验证：策略源检查 `Registry.pol`，运行态检查管理员权限下的 `Get-NetFirewallRule -PolicyStore ActiveStore` 或 wf.msc。只在 Policies 注册表键里看到字符串不能证明规则已进入防火墙引擎。

### 如何添加能在 gpedit.msc 中看到的规则

当前项目的固定实现不是 `reg add`、普通 netsh 或 `New-NetFirewallRule`，而是通过 Windows LocalGPO COM 接口修改组策略源。具体步骤如下：

1. 使用 COM CLSID `{EA502722-A23D-11D1-A7D3-0000F87571E3}` 创建本地组策略对象，并按 IID `{EA502723-A23D-11D1-A7D3-0000F87571E3}` 取得 `IGroupPolicyObject` 接口。
2. 调用 `OpenLocalMachineGPO(GPO_OPEN_LOAD_REGISTRY)`；当前 `GPO_OPEN_LOAD_REGISTRY=1`。
3. 调用 `GetRegistryKey(GPO_SECTION_MACHINE)` 取得本地计算机策略的注册表视图；当前 `GPO_SECTION_MACHINE=2`。
4. 在该视图下打开或创建 `Software\Policies\Microsoft\WindowsFirewall\FirewallRules`。这里不是直接操作普通 `HKLM:\SOFTWARE\Policies` 运行键，而是操作 IGroupPolicyObject 提供的策略视图。
5. 删除当前调用方拥有的旧 GUID 值，再以新 GUID 为值名写入 Windows 防火墙 `v2.30|...|` 规则字符串。规则正文必须保留稳定 `Name=` 和精确 `App=`，用于检查、重建和清理。

   当前 helper 实际生成的规则正文结构如下：

   ```text
   # 普通更新程序：按目标 EXE 完整路径允许出站
   v2.30|Action=Allow|Active=TRUE|Dir=Out|App=C:\path\app.exe|Name=<RuleGroup> - app.exe|Desc=WinBox GPO persistent outbound allow|

   # 路径命名模式：规则显示名称直接使用 EXE 完整路径
   v2.30|Action=Allow|Active=TRUE|Dir=Out|App=C:\path\app.exe|Name=C:\path\app.exe|Desc=WinBox GPO persistent outbound allow|

   # 工具箱随包 curl：GPO 模式只按程序路径允许出站
   v2.30|Action=Allow|Active=TRUE|Dir=Out|App=C:\path\curl.exe|Name=WinToolbox Direct - Bundled curl|Desc=WinToolbox direct-download bundled curl rule|

   # DNS Client：只允许 Dnscache 服务的 UDP 53 出站
   v2.30|Action=Allow|Active=TRUE|Dir=Out|App=C:\Windows\System32\svchost.exe|Svc=Dnscache|Protocol=17|RPort=53|Name=WinToolbox Direct - DNS|Desc=WinToolbox direct-download DNS Client rule|
   ```

   不要在业务 BAT 中手工拼这些字符串；这里仅说明 helper 实际写入的内容。规则字段变化必须集中修改 helper，并验证目标系统能够把规则加载进 ActiveStore。
6. 调用：

   ```text
   Save(
       machine=true,
       add=true,
       extensionGuid={35378EAC-683F-11D2-A89A-00C04FBBCFA2},
       appGuid={0F6B957D-509E-11D1-A7CC-0000F87571E3}
   )
   ```

   该步骤才会真正更新 `%SystemRoot%\System32\GroupPolicy\Machine\Registry.pol`，这是让规则出现在 gpedit.msc 中的关键。
7. 执行 `gpupdate.exe /target:computer /force`，将 `Registry.pol` 应用到 `HKLM\SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules` 和防火墙运行态。
8. 刷新或重新打开 gpedit.msc，在“计算机配置 → Windows 设置 → 安全设置 → 高级安全 Windows Defender 防火墙 → 出站规则”中检查规则；再用 wf.msc 或管理员 ActiveStore 查询确认引擎确实加载。

本项目把以上 COM/C# 逻辑集中在 `Script\更新\WinBoxGPO防火墙.ps1` 的 `LocalGpoFirewallStore` 中。业务 BAT **只允许调用 helper**，不得复制一套 COM 代码，也不得自行向 Policies 运行键写值。

以下方式不能实现当前要求：

- `reg add HKLM\SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules ...`：只改策略应用结果，gpedit.msc 看不到，刷新策略后还可能覆盖或残留。
- `netsh advfirewall firewall add rule ...`：创建普通本地规则，可在 wf.msc 看到，但不属于 LocalGPO，gpedit.msc 看不到；仅用于 `AllowLocalPolicyMerge` 未关闭的普通模式。
- `New-NetFirewallRule -PolicyStore localhost ...`：目标系统实测抛出“找不到网络路径”，当前项目禁止将它作为 LocalGPO 实现。
- 只向 IGroupPolicyObject 的策略视图写值但不调用 `Save()` / `gpupdate`：不会完成 `Registry.pol`、Policies 运行键和 ActiveStore 的同步。

新增 gpedit 可见规则时，调用方应使用以下形式，而不是直接实现写策略：

```bat
:: 单个程序
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" ^
  -Elevate -ResultPath "%FW_RESULT%" -RuleGroup "WinBox Example" ^
  -ProgramPath "C:\software\Example\example.exe"

:: 多个程序：竖线分隔，禁止逗号拼接
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" ^
  -Elevate -ResultPath "%FW_RESULT%" -RuleGroup "WinBox Example" ^
  -ProgramPathText "C:\software\Example\a.exe|C:\software\Example\b.exe"

:: 工具箱窗口级 curl + DNS 两规则
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" ^
  -DirectDownload -ResultPath "%FW_RESULT%" -ProgramPath "%CURL_PATH%"
```

删除同一批规则时增加 `-Remove`；普通权限预检时使用 `-Check` 且不传 `-Elevate`。创建和删除必须用同一个 `-RuleGroup` 或同一个 `-DirectDownload` 模式，helper 才能准确识别所有权。

### LocalGPO Helper 调用约定

`WinBoxGPO防火墙.ps1` 是直连下载和更新脚本共用的策略写入入口：

- `-ResultPath <文件>`：创建或删除完成后写入 CRLF 结尾的 `OK`；失败写 `ERROR: 原因`。BAT 必须同时检查 PowerShell 退出码、结果文件存在和 `findstr /x /c:"OK"`。
- `-Elevate`：当前进程非管理员时请求 UAC，并等待提升后的 helper 返回真实退出码。
- `-Check`：只读 `Registry.pol`，不修改策略、不请求 UAC；匹配失败返回非零。
- `-Remove`：删除当前调用方拥有的规则，再执行 `gpupdate`。
- `-DirectDownload`：固定维护 `WinToolbox Direct - Bundled curl` 和 `WinToolbox Direct - DNS` 两条规则。
- `-FullPathRuleNames`：使用 EXE 完整路径作为规则显示名称；helper 会同时按 `RuleGroup` 旧前缀和目标程序路径清理旧规则，避免切换命名方式后出现重复项。仅在明确要求路径命名时使用。
- 单个程序路径可用 `-ProgramPath "C:\path\app.exe"`。
- 多个程序路径必须用 `-ProgramPathText "C:\path\a.exe|C:\path\b.exe"`；禁止写成 `-ProgramPath "a.exe","b.exe"`，通过 `powershell.exe -File` 时可能被绑定成一个带逗号的不存在路径。
- `-RuleGroup` 是普通更新规则的名称前缀；helper 会先删除同前缀旧规则，再为本次存在的程序重新生成 GUID 值。
- helper 使用随脚本路径定位，不得把开发机绝对路径保存进 BAT 或配置。

修改 helper 后必须同步检查所有调用方，尤其是 `ensure_direct_download_firewall.bat`、Throne、hysteria、mihomo 更新脚本；同时解析 PowerShell 语法、运行 `-SelfTest`，并完成一次真实创建和删除验证。

## 直连下载防火墙设计

实现文件：`Script\下载\bin\ensure_direct_download_firewall.bat`。目标是在工具箱窗口打开期间为随包 curl 和 DNS Client 临时提供直连通道；关闭窗口后必须删除，不是长期规则。

### 规则名称和范围

| 名称 | 创建条件 | 实际范围 |
| --- | --- | --- |
| `WinToolbox Direct - Bundled curl` | 本地策略可合并时由 netsh 创建；GPO 锁定时由 LocalGPO helper 创建 | 本地模式：随包 `bin\curl\curl.exe`、出站 TCP 80/443、所有配置文件；GPO 模式：仅限定随包 curl 完整路径和出站允许，协议/端口为 Any |
| `WinToolbox Direct - DNS` | 与 curl 规则成对创建和删除 | `svchost.exe`、服务 `Dnscache`、出站 UDP 53 |
| `WinToolbox Direct Permit` | 仅检测到活动 IPsec 策略时创建 | `permit` 筛选操作 |
| `WinToolbox Direct TCP 80-443` | 仅检测到活动 IPsec 策略时创建 | 本机到任意地址的 TCP 80/443；旧版 `netsh ipsec static` 不能按程序限制 |

GPO curl 规则当前故意不写 `Protocol` / `RPort`：实测 `v2.30|Protocol=6|RPort=80,443|...` 虽能留下策略字符串，但在目标系统不会进入 ActiveStore，导致 gpedit/wf.msc 只出现 DNS 规则。不得未经 ActiveStore 实测就恢复逗号端口列表。GPO 模式范围因此比本地 TCP 80/443 规则更宽，但仍只允许随包 curl 程序。

### 自动添加和删除生命周期

1. 只有根配置 `os=虚拟机` 时，`Windows工具箱.bat` 才管理直连防火墙；主机模式和未知模式不创建、不删除，也不弹相关 UAC。
2. 工具箱窗口加载时，`ensureDirectDownloadFirewall()` 通过 `Shell.Application.ShellExecute(..., "runas", ...)` 调用 `ensure_direct_download_firewall.bat --elevated`。
3. BAT 检查随包 `curl.exe`，再读取 Domain/Private/Public 三个配置文件的 `AllowLocalPolicyMerge`。任一值为 `0` 即按 GPO 锁定模式处理。
4. GPO 锁定模式调用 LocalGPO helper，成对重建 curl 和 DNS 规则；普通模式使用 `netsh advfirewall firewall add rule` 创建本地规则。
5. 若存在活动 IPsec 策略，再创建 `WinToolbox Direct Permit` 和 `WinToolbox Direct TCP 80-443`；没有活动策略时跳过，不视为失败。
6. 窗口卸载时，`cleanupDirectDownloadFirewall()` 以管理员权限调用 `--cleanup`。GPO 模式通过 helper `-Remove -DirectDownload` 从 `Registry.pol` 删除两条规则并执行 `gpupdate`；本地模式按固定名称执行 netsh delete；最后删除 IPsec 对象。
7. 主界面当前不传 `--watch`，正常关闭依赖 `window.onunload`；`--watch <HTA_PID>` 仍保留为备用异常退出监控入口。

这套生命周期的不可破坏要求是：**打开后 ActiveStore 必须从 0 变成 2，关闭后必须从 2 变成 0**。不能只验证注册表字符串或 `Registry.pol` 中的名称。

### 检查、退出码和排查

- `--check`：按当前系统模式检查两条规则；GPO 模式读取 `Registry.pol`，不弹 UAC。两条都存在返回 `0`，任一缺失返回 `1`。
- `--self-test`：验证 BAT 能定位随包 curl，不修改系统；成功返回 `0`。
- curl 缺失返回 `2`；规则/IPsec 创建失败返回 `3`；结果协议或创建后验证失败返回 `4`；未提升、UAC 取消或提升失败返回 `5`。
- HTA 对创建和清理异常采用静默 `try/catch`，用户界面不会显示详细原因。排查时应独立运行 BAT，检查退出码、helper 结果文件、`Registry.pol`、运行时 Policies 键和管理员 ActiveStore。
- `--cleanup` 按固定名称删除，禁止手工创建同名长期规则，否则工具箱关闭时会一并删除。
- 主机模式不会主动清理以前异常退出遗留的规则；需要时由管理员显式执行 `ensure_direct_download_firewall.bat --cleanup`。

### 文件职责

| 文件 | 职责 |
| --- | --- |
| `Windows工具箱.bat` | 只负责虚拟机模式判断、窗口加载/卸载生命周期和 `runas` 启动；不直接写防火墙或注册表。 |
| `Script\下载\bin\ensure_direct_download_firewall.bat` | 检测策略模式，创建、检查和删除直连防火墙/IPsec 规则，并定位随包 curl。 |
| `Script\更新\WinBoxGPO防火墙.ps1` | 通过 `IGroupPolicyObject` 读写 LocalGPO，刷新策略并提供统一结果协议。 |
| `Script\下载\bin\direct_network_config.bat` | 只配置当前下载进程的直连/代理环境变量，不创建防火墙规则。 |
| `Script\下载\bin\config-NW.ini` | 只保存 `proxyEnabled` 和 HTTP 代理端点，不保存规则、GUID 或管理员状态。 |

不要把窗口级直连规则移到单个下载脚本中，否则每个下载任务会重复申请 UAC，并可能在并发任务之间互相删除规则。

## 更新脚本的持久 LocalGPO 规则

Throne、hysteria、mihomo 等更新脚本在程序复制成功后，可调用 `WinBoxGPO防火墙.ps1` 为目标程序创建长期出站规则。这些规则不同于工具箱窗口级直连规则，不随工具箱关闭自动删除。

- hysteria、mihomo 当前各传一个 `-ProgramPath`。
- Throne 同时包含 `Throne.exe` 和 `ThroneCore.exe`，必须使用 `-ProgramPathText "路径1|路径2"`。
- v2rayN 同时包含 `v2rayN.exe`、`sing-box.exe`、`xray.exe`，使用 `-ProgramPathText` 传入三个路径，并通过 `-FullPathRuleNames` 让规则显示名称直接等于各 EXE 完整路径。
- 调用前必须验证每个目标 EXE 已复制成功；helper 也会再次检查文件存在。
- 更新脚本失败信息必须保留安装结果，给出 `firewall-launch.log` 和 `firewall-result.txt`；防火墙失败不得谎报整体成功，也不应回滚已经成功更新的程序文件。
- 结果文件若出现 `program does not exist: path1,path2`，说明多路径被错误绑定成一个逗号字符串，应检查调用方是否误用了 `-ProgramPath`。
- 改规则组前先搜索旧规则名和所有调用方。规则组由调用脚本传入，文档不要依赖易变的大小写拼写；helper 按实际 `-RuleGroup` 前缀识别所有权。

验证更新规则时至少检查：结果文件为 `OK`、`Registry.pol` 含全部目标程序规则、运行时 Policies 键数量正确；若要确认真实生效，再以管理员权限检查 ActiveStore。

## CloudflareST 临时网络规则

实现文件：`Script\设置\CloudflareST一键优选IP.bat`。这套规则和直连下载规则不同：它只服务 CloudflareST 优选期间的 HTTPS 探测，强调“本次创建、本次删除”。

当前 CloudflareST 的 GPO 锁定分支仍是历史实现：直接 `reg add` / `reg delete` Policies 运行键，因此规则可能临时生效，但**不能保证在 gpedit.msc 中可见**，也不符合上文新的 LocalGPO 统一规则。维护时不得复制该实现到其它脚本；如果要求 CloudflareST 规则也在 gpedit 可见，必须迁移到 `WinBoxGPO防火墙.ps1` 或同一 `IGroupPolicyObject` 服务层，并保留现有所有权状态和任务结束清理语义。

### 规则和清理策略

- 防火墙规则名：`WinToolbox CloudflareST Temporary`。
- 本地或 GPO 规则均限定为 `bin\CloudflareST.exe` 的出站访问。
- 若存在活动 IPsec 策略，创建 `WinToolbox CloudflareST Temporary TCP 443`，只允许 TCP 443。
- 只有本次确实创建的防火墙、IPsec rule、filterlist、filteraction 才会设置 `CF_CREATED_*` 标记并写入 `%LOCALAPPDATA%\WinToolbox\network-guard\cloudflarest_network_guard.cmd`。
- 正常完成、错误回滚和下次启动前都会读取状态文件并清理。已有同名系统规则不会被标记为本次创建，因此不会被该脚本删除。
- 任务启动前先回收上次异常中断遗留的状态，再创建临时通道；CloudflareST 退出后立即清理网络规则，之后才处理结果文件和桌面复制。
- UAC 前先读取当前用户桌面目录，并通过 `--desktop` 参数交给提升后的进程，避免管理员账户导致结果被保存到错误桌面。

## 修改和验证要求

1. 改 BAT 前确认编码。中文 BAT 使用 GBK+CRLF；下载/更新 BAT 修改后至少执行一次对应的 `--self-test`，或在安全参数下用 `cmd /d /s /c call` 验证启动。
2. 改 `Windows工具箱.bat` 前先备份 bytes；改后用 GBK 解码检查开头仍是 `<!-- ::`，检查无 BOM、无 `\r\r\n`、无乱码，并用 Node 或等价 JavaScript 解析器检查 HTA 脚本语法。
3. 改按钮时只改目标按钮。优先复用已有 `shell('分类\\脚本.bat')` 调用；若必须独立启动，说明原因、校验目标文件存在，并验证 Windows Script Host 实际可启动该 BAT。
4. 改防火墙规则时同时验证本地模式、GPO 模式、IPsec 存在和不存在、UAC 拒绝、创建失败、正常关闭清理、异常中断后的恢复。
5. 不要记录或提交下载产物、临时 VBS、`result.csv`、`network-guard` 状态文件或用户机器绝对路径。
