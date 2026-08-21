# 脚本开发帮助文档内容。
# 本模块提供给 SoftwareItemDialog 帮助按钮和 SoftwareItemsPage 帮助按钮复用。
# 内容以当前脚本执行器的实际调用约定为准，面向用户新增下载项和更新脚本。

HELP_HTML = r"""
<style>
body { width: 100%; max-width: 100%; margin: 0; padding: 0; }
p, li, td, th { white-space: normal; word-wrap: break-word; }
table { width: 100%; max-width: 100%; border-collapse: collapse; }
td, th { vertical-align: top; }
pre, code { white-space: pre-wrap; word-wrap: break-word; max-width: 100%; }
</style>

<h2>一、先了解脚本会做什么</h2>
<p>本帮助用于新增软件配置中的下载链接、当前版本检测和更新脚本。脚本只支持 <code>.py</code> 与 <code>.bat</code>，必须保存在 <code>user_scripts</code> 目录内。推荐按用途放入以下目录：</p>
<ul>
  <li><code>user_scripts/download_link/python/</code>：Python 下载链接脚本</li>
  <li><code>user_scripts/download_link/bat/</code>：BAT 下载链接脚本</li>
  <li><code>user_scripts/version_check/</code>：当前版本检测脚本</li>
  <li><code>user_scripts/update/</code>：自定义更新和更新后脚本</li>
</ul>
<p>下载链接脚本<strong>只负责返回下载信息，不要自行下载文件</strong>。WinBox 会使用 aria2 下载返回的地址。直连模式只走真正直连；代理模式只使用 WinBox 代理或系统代理。直连失败时由用户在下载页面决定是否切换代理。</p>
<p>脚本是可执行代码。只添加你信任的脚本；WinBox 不会自动复制、改名或覆盖脚本和同目录资源。</p>
<hr>

<h2>二、下载链接脚本的统一约定</h2>
<p>WinBox 会从标准输出中读取第一个 JSON 对象。请只输出一个结果 JSON，不要输出调试日志、进度条或第二个 JSON。成功时退出码为 <code>0</code>；失败时输出失败 JSON 后以非零退出。</p>

<h3>成功结果</h3>
<p>成功结果必须有 <code>success: true</code>，并提供顶层 <code>url</code>，或提供非空的 <code>downloads</code> 列表。推荐完整格式如下：</p>
<pre>{
  "success": true,
  "name": "软件名称",
  "version": "1.2.3",
  "url": "https://example.com/package.zip",
  "filename": "package.zip",
  "architecture": "x64",
  "source": "https://example.com/releases",
  "notes": "可选说明"
}</pre>
<table>
<tr><th>字段</th><th>要求</th><th>说明</th></tr>
<tr><td><code>success</code></td><td>必填</td><td>成功时为 <code>true</code>。</td></tr>
<tr><td><code>url</code></td><td>单文件必填</td><td>下载直链。旧字段 <code>download_url</code> 仍兼容，但新脚本请使用 <code>url</code>。</td></tr>
<tr><td><code>downloads</code></td><td>多文件时必填</td><td>列表中每项至少有 <code>url</code>，推荐同时提供 <code>filename</code> 与 <code>name</code>。</td></tr>
<tr><td><code>name</code>、<code>version</code></td><td>推荐</td><td>用于界面显示、版本比较和问题定位。</td></tr>
<tr><td><code>filename</code></td><td>推荐</td><td>保存文件名。不填时由下载地址推断，带查询参数的地址可能推断不准。</td></tr>
<tr><td><code>architecture</code></td><td>推荐</td><td><code>x64</code>、<code>x86</code> 或软件实际唯一架构。</td></tr>
<tr><td><code>source</code></td><td>推荐</td><td>发布页或来源页地址。旧字段 <code>source_url</code> 不作为新脚本模板。</td></tr>
</table>
<p><code>downloads</code> 必须是非空列表，每项都必须是对象并提供非空的 HTTP/HTTPS <code>url</code>。多文件会按列表顺序下载到同一个软件目录；每项应提供唯一的 <code>filename</code>，避免文件互相覆盖。WinBox 不会自动附加 Cookie、Referer 或自定义请求头，也不会自动推断多个下载包之间的更新顺序。</p>

<h3>失败结果</h3>
<pre>{
  "success": false,
  "name": "软件名称",
  "error": "无法获取发布页：HTTP 403。请检查网络或脚本中的地址。"
}</pre>
<p><code>error</code> 要说明哪个地址、文件或步骤失败，以及用户下一步该检查什么。</p>

<h3>架构参数</h3>
<p>Python 会收到 <code>--arch x64</code> 或 <code>--arch x86</code>；BAT 的第一个参数 <code>%~1</code> 是相同的架构值。软件只有一个架构时，脚本仍应接受该参数，并返回实际文件的 <code>architecture</code>。</p>
<hr>

<h2>三、Python 下载脚本</h2>
<p>Python 源文件使用 UTF-8。打包版由 WinBox 自带的 <code>WinBoxScriptHost.exe</code> 执行，用户电脑不需要安装 Python。可以使用 Python 标准库和 <code>requests</code>；<code>requests</code> 是唯一明确随 WinBox 提供的第三方库，其他 pip 包不会自动加入脚本宿主。不要把 <code>sys.executable</code> 当作用户电脑的 Python。</p>
<p>脚本会在脚本目录中运行，并可导入同目录辅助模块。网络请求自动继承 WinBox 当前网络通道；需要调用 curl 时读取环境变量 <code>WINBOX_CURL</code>，不要假设系统已安装 curl。</p>
<pre>import argparse
import json
import sys
import urllib.request

def output(data, code=0):
    print(json.dumps(data, ensure_ascii=False))
    raise SystemExit(code)

parser = argparse.ArgumentParser()
parser.add_argument("--arch", default="x64", choices=("x64", "x86"))
args = parser.parse_args()

try:
    # 在这里请求发布页，并按 args.arch 选择对应文件。
    url = "https://example.com/app-x64.zip"
    output({
        "success": True,
        "name": "示例软件",
        "version": "1.2.3",
        "url": url,
        "filename": "app-x64.zip",
        "architecture": args.arch,
        "source": "https://example.com/releases",
    })
except Exception as exc:
    output({"success": False, "name": "示例软件", "error": str(exc)}, 1)
</pre>

<h3>GitHub Releases 强制规则</h3>
<ul>
  <li>不要调用 <code>api.github.com</code>。未认证 API 容易达到频率限制并返回 403。</li>
  <li>用 <code>https://github.com/作者/仓库/releases/latest</code> 的 HTTP <code>HEAD</code> 请求取得最终跳转地址，请求应带 <code>User-Agent</code>，再从 <code>/releases/tag/&lt;tag&gt;</code> 提取 tag。</li>
  <li>下载地址按 <code>https://github.com/作者/仓库/releases/download/&lt;tag&gt;/&lt;文件名&gt;</code> 拼接。tag 是否有 <code>v</code> 前缀与文件名是否有前缀，要以实际 Release Asset 名称为准。</li>
  <li>tag 用于拼下载地址，不一定适合直接作为比较版本。返回 <code>version</code> 前，按该软件的实际规则标准化，例如把 <code>v1.2.3</code> 处理为 <code>1.2.3</code>。</li>
</ul>
<hr>

<h2>四、BAT 下载脚本</h2>
<p>含中文的 BAT 只能使用以下两种组合：<strong>GBK + <code>chcp 936</code></strong>，或<strong> UTF-8（无 BOM）+ <code>chcp 65001</code></strong>。所有 BAT 必须使用 CRLF 行尾。第一行必须是 <code>@echo off</code>，第二行必须是与编码一致的 <code>chcp</code>。保存下载项时 WinBox 只检查脚本路径和扩展名，不会替你检查 BAT 编码、语法或联网地址；请先用 <code>cmd /c 脚本路径</code> 单独测试。</p>
<p>网络下载 BAT 必须使用 WinBox 注入的 <code>%WINBOX_CURL%</code>，不要写裸 <code>curl</code> 或依赖系统 curl。相邻的 PowerShell 辅助脚本只用于解析本地文件；不要在其中改用 <code>Invoke-WebRequest</code> 联网。</p>
<pre>@echo off
chcp 65001 &gt;nul 2&gt;&amp;1
setlocal EnableExtensions EnableDelayedExpansion

set "ARCH=%~1"
if "%ARCH%"=="" set "ARCH=x64"
if not defined WINBOX_CURL (
    echo {"success":false,"error":"缺少 WinBox 内置 curl。请补全发布包的 bin 文件夹。"}
    exit /b 1
)

set "REPO=owner/repo"
for /f "usebackq delims=" %%U in (`"%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "https://github.com/%REPO%/releases/latest"`) do set "LATEST_URL=%%U"
rem 从 LATEST_URL 提取 tag，再按实际 Asset 文件名构造 DOWNLOAD_URL。

if not defined DOWNLOAD_URL (
    echo {"success":false,"name":"示例软件","error":"无法确定下载地址。请检查发布页和文件名规则。"}
    exit /b 1
)
echo {"success":true,"name":"示例软件","version":"1.2.3","url":"%DOWNLOAD_URL%","filename":"app-%ARCH%.zip","architecture":"%ARCH%"}
exit /b 0</pre>
<p>同目录辅助文件使用 <code>%~dp0</code> 定位；临时文件写入 <code>%TEMP%</code> 并在结束时删除。Windows 更新和 Firefox 扩展等现有包装脚本有额外参数，不是新普通下载项的模板。</p>
<hr>

<h2>五、当前版本检测脚本</h2>
<p>当“当前版本检测方式”选择“运行自定义版本脚本”时，脚本同样支持 Python 或 BAT，也按上述编码和脚本宿主规则运行。它必须在 15 秒内结束，只负责读取本机版本，不要下载文件、安装软件或修改系统。成功时至少输出：</p>
<pre>{"success": true, "version": "1.2.3"}</pre>
<p>失败时输出 <code>{"success": false, "error": "原因"}</code> 后以非零退出。不要只输出纯文本版本号。</p>
<hr>

<h2>六、更新策略与自定义更新脚本</h2>
<p>优先选择内置策略：<code>download_only</code>（只下载）、<code>run_installer</code>（运行安装包）、<code>extract_copy</code>（解压复制）或 <code>multi_target_copy</code>（单文件复制）。只有内置策略无法表达完整流程时才使用 <code>custom_script</code>。</p>
<p><code>custom_script</code> 只接管<strong>核心安装、解压或替换动作</strong>。除 <code>download_only</code> 外，WinBox 仍会按已启用的配置执行签名验证、进程处理、备份、删除规则、额外复制、恢复和下载包清理等公共步骤。<code>extract_copy</code> 会先验证解压成功，再执行更新前删除。不要在脚本里重复已通过配置启用的动作。</p>
<p>自定义更新脚本和更新后脚本收到相同的 5 个位置参数：</p>
<table>
<tr><th>参数</th><th>Python</th><th>BAT</th><th>说明</th></tr>
<tr><td>下载包</td><td><code>sys.argv[1]</code></td><td><code>%~1</code></td><td>已下载的安装包或压缩包真实路径。</td></tr>
<tr><td>安装目录</td><td><code>sys.argv[2]</code></td><td><code>%~2</code></td><td>配置的 <code>install_dir</code>；未填时传 <code>.</code>。</td></tr>
<tr><td>目标目录</td><td><code>sys.argv[3]</code></td><td><code>%~3</code></td><td>配置的 <code>target_dir</code>；未填时传 <code>.</code>。</td></tr>
<tr><td>软件名称</td><td><code>sys.argv[4]</code></td><td><code>%~4</code></td><td>当前软件名称；为空时传 <code>.</code>。</td></tr>
<tr><td>工作目录</td><td><code>sys.argv[5]</code></td><td><code>%~5</code></td><td>本次更新独立、可写的工作目录。</td></tr>
</table>
<p>更新脚本的当前工作目录就是第 5 个参数，所有相对路径都会读写这里。所有临时解压、下载包副本、日志和生成文件都必须写入第 5 个参数。读取随脚本发布的模板、配置或工具时，BAT 用 <code>%~dp0</code>，Python 用 <code>Path(__file__).parent</code> 定位；这些脚本资源目录只读，不能写入临时文件。成功时 WinBox 清理工作目录；失败时保留现场用于排查。</p>
<p>需要管理员权限时，在更新项配置中开启“需要管理员权限”。该选项目前用于运行安装包和自定义更新脚本，后置脚本会继承同一提权路径；不要在脚本内另行提权。脚本必须同步等待实际操作完成：BAT 使用 <code>exit /b 0</code> / <code>exit /b 1</code> 返回真实结果；Python 使用 <code>sys.exit(0)</code> / <code>sys.exit(1)</code>。使用 7-Zip、安装器等外部工具前先检查存在性，并在错误中说明缺少的工具和处理建议。</p>
<pre>@echo off
chcp 936 &gt;nul 2&gt;&amp;1
setlocal
set "PACKAGE=%~1"
set "INSTALL_DIR=%~2"
set "TARGET_DIR=%~3"
set "APP_NAME=%~4"
set "WORK_DIR=%~5"

if not exist "%PACKAGE%" (
    echo 下载包不存在：%PACKAGE%
    exit /b 1
)
set "SEVEN_ZIP=%~dp0..\..\bin\7zip\7z.exe"
if not exist "%SEVEN_ZIP%" (
    echo 缺少 7-Zip。请补全 WinBox 随包工具或安装 7-Zip。
    exit /b 1
)
"%SEVEN_ZIP%" x "%PACKAGE%" -o"%WORK_DIR%\extracted" -y
if errorlevel 1 exit /b 1
rem 验证解压结果后，再执行本策略无法表达的安装或替换动作。
exit /b 0</pre>
<p>更新后脚本只在核心更新成功后执行。后置脚本失败会使本次更新失败；若后置脚本还需要读取下载包，请不要启用“更新后清理下载包”。</p>
<hr>

<h2>七、路径令牌与保存</h2>
<p>配置内可使用 <code>{APP_DIR}</code>（WinBox 根目录）、<code>{USER_DOWNLOADS}</code>（当前用户下载目录）和 <code>{USER_HOME}</code>（当前用户家目录）。脚本实际收到的 5 个更新参数始终是真实路径，不是令牌。</p>
<p>保存下载项前，确认脚本文件存在、脚本类型与扩展名一致，图标和同目录辅助资源也已放好。导入配置只导入配置数据，不保证外部脚本、图标或工具一定存在。</p>
"""


def get_help_html():
    """返回脚本开发帮助弹窗使用的 HTML。"""

    return HELP_HTML
